import functools
import logging
import secrets
import threading
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
import mysql.connector

import config
import ingest
from store import db, read
import worker

# --- APP & ERROR HANDLERS ---

logger = logging.getLogger(__name__)
config.load_env(refresh=True)
app = FastAPI(title="Data Checker Airline ETL API", version="1.0")

_ETL_ERRORS: tuple[tuple[type[Exception], int, str | None], ...] = (
    (db.MissingReport, 404, None),
    (db.InvalidQuery, 422, "Parameter tidak sah."),
    (mysql.connector.Error, 503, "MySQL tidak tersedia."),
    (db.DatabaseConfigurationError, 503, "Konfigurasi MySQL belum lengkap."),
)

for _exc_type, _status, _fixed in _ETL_ERRORS:
    async def _etl_error_handler(
        _request: Request, exc: Exception, _s: int = _status, _f: str | None = _fixed,
    ) -> JSONResponse:
        return JSONResponse(status_code=_s, content={"detail": _f if _f is not None else str(exc)})

    app.add_exception_handler(_exc_type, _etl_error_handler)


# --- AUTH & ROUTES ---

# Function to verify Bearer token using constant-time compare, because private ETL routes require auth
def _authenticate(authorization: str | None) -> None:
    if not config.ETL_CONTROL_TOKEN:
        raise HTTPException(status_code=503, detail="Token layanan ETL belum dikonfigurasi.")
    if not isinstance(authorization, str):
        raise HTTPException(status_code=401, detail="Autentikasi diperlukan.", headers={"WWW-Authenticate": "Bearer"})
    scheme, separator, supplied = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not secrets.compare_digest(supplied, config.ETL_CONTROL_TOKEN):
        raise HTTPException(status_code=401, detail="Autentikasi ditolak.", headers={"WWW-Authenticate": "Bearer"})


# Function to launch one background ETL run on its own DB connections and signal 202/409 immediately
@app.post("/runs")
def start_run(month: str, run_id: UUID, authorization: str | None = Header(default=None)) -> JSONResponse:
    _authenticate(authorization)
    try:
        month_date = config.parse_month(month)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Gunakan bulan YYYY-MM, misalnya 2026-08.") from exc

    canonical_id = str(run_id)
    month_text = month_date.strftime("%Y-%m")
    ready = threading.Event()
    slot: dict[str, Any] = {}

    def on_started(status: dict[str, Any]) -> None:
        slot["status"] = status
        ready.set()

    load_records = functools.partial(ingest.fetch_month, month_text)

    def execute_run() -> None:
        try:
            outcome = worker.run(
                month_date, load_records, source="hubnet", run_id=canonical_id, on_started=on_started,
            )
            if not ready.is_set():
                slot["status"] = outcome
        except BaseException as exc:
            if not ready.is_set():
                slot["error"] = exc
            else:
                logger.exception("Background ETL run %s failed.", canonical_id)
        finally:
            ready.set()

    threading.Thread(target=execute_run, name=f"etl-{canonical_id}", daemon=True).start()
    if not ready.wait(timeout=15.0):
        raise HTTPException(status_code=504, detail=f"Worker belum mengonfirmasi run; periksa run_id {canonical_id}.")

    err = slot.get("error")
    if isinstance(err, (db.WorkerBusy, db.RunConflict)):
        raise HTTPException(status_code=409, detail="Run sedang berlangsung atau run_id tidak cocok.")
    if isinstance(err, (mysql.connector.Error, db.DatabaseConfigurationError)):
        raise HTTPException(status_code=503, detail="Layanan data sedang tidak tersedia.")
    if err is not None:
        raise HTTPException(status_code=503, detail="Gagal memulai pemeriksaan.")

    status = slot["status"]
    return JSONResponse(status_code=202 if status["running"] else 200, content=status)


# Function to read exact status of one run_id without mutating database state
@app.get("/runs/{run_id}")
def get_run(run_id: UUID, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authenticate(authorization)
    return read.run_status(run_id=str(run_id))
