import logging
import secrets
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
import mysql.connector

import config
from store import db, read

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


# Function to enqueue one ETL run into DB2 without holding HUBNET or DB1 credentials, returning 202/200/409
@app.post("/runs")
def start_run(month: str, run_id: UUID, authorization: str | None = Header(default=None)) -> JSONResponse:
    _authenticate(authorization)
    try:
        month_date = config.parse_month(month)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Gunakan bulan YYYY-MM, misalnya 2026-08.") from exc

    try:
        status = db.enqueue_run(month_date, str(run_id), source="hubnet")
    except (db.WorkerBusy, db.RunConflict) as exc:
        raise HTTPException(status_code=409, detail="Run sedang berlangsung atau run_id tidak cocok.") from exc

    return JSONResponse(status_code=202 if status["running"] else 200, content=status)


# Function to read exact status of one run_id without mutating database state
@app.get("/runs/{run_id}")
def get_run(run_id: UUID, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authenticate(authorization)
    return read.run_status(run_id=str(run_id))
