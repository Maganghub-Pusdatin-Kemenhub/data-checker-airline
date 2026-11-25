from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from typing import Any, Literal
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
import mysql.connector

import config
from store import control, errors, read

logger = logging.getLogger(__name__)


# --- RECOVERY & LIFESPAN HELPERS ---

# Function to reconcile DB1 deliveries in background loop, because DB2 acknowledgements mirror asynchronously
def _source_maintenance(stop: threading.Event) -> None:
    previous_error: tuple[str, Any] | None = None
    while not stop.is_set():
        try:
            control.reconcile_source_deliveries(stop_event=stop)
            if previous_error is not None:
                logger.info("Source delivery reconciliation recovered.")
            previous_error = None
        except (mysql.connector.Error, errors.DatabaseConfigurationError, errors.SourceIntegrityError) as exc:
            key = (type(exc).__name__, getattr(exc, "errno", None))
            if key != previous_error:
                logger.warning("Source reconciliation deferred (%s, errno=%s).", *key)
            previous_error = key
        stop.wait(5)                            # wait 5s between reconciliation passes


# Function to recover idle interrupted runs at startup and run split maintenance, because clean boots heal state
@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    _recover_all_if_idle()
    stop = threading.Event()
    maintenance: threading.Thread | None = None
    if control.is_split_mode():
        maintenance = threading.Thread(
            target=_source_maintenance, args=(stop,), name="source-delivery-reconciliation", daemon=True,
        )
        maintenance.start()
    try:
        yield
    finally:
        stop.set()
        if maintenance is not None:
            maintenance.join(timeout=12)      # give in-flight DB batch up to 12s to finish cleanly


# --- APP & ERROR HANDLERS ---

app = FastAPI(title="Data Checker Airline ETL Control", version="1.0", lifespan=_lifespan)


# Function to map MySQL driver errors to HTTP 503, because control callers retry on DB outages
@app.exception_handler(mysql.connector.Error)
async def mysql_unavailable(_request: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "MySQL tidak tersedia."})


# Function to map missing DB env config to HTTP 503
@app.exception_handler(errors.DatabaseConfigurationError)
async def mysql_configuration_unavailable(_request: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Konfigurasi MySQL belum lengkap."})


# Function to map invalid run_id errors to HTTP 422
@app.exception_handler(read.InvalidQuery)
async def invalid_query(_request: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "run_id tidak sah."})


# --- AUTH, STATUS & WORKER HELPERS ---

# Function to verify Bearer token using constant-time compare, because private ETL triggers need auth
def _authenticate(authorization: str | None) -> None:
    expected = config.ETL_CONTROL_TOKEN
    if not expected:
        raise HTTPException(status_code=503, detail="Token layanan ETL belum dikonfigurasi.")
    if not isinstance(authorization, str):
        raise HTTPException(status_code=401, detail="Autentikasi diperlukan.", headers={"WWW-Authenticate": "Bearer"})
    scheme, separator, supplied = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Autentikasi ditolak.", headers={"WWW-Authenticate": "Bearer"})


# Function to read current run status across DB2 and DB1, because callers poll either ingest or publication progress
def _status(run_id: str, *, ingest_only: bool = False) -> dict[str, Any] | None:
    try:
        return control.get_control_run_status(run_id, ingest_only=ingest_only)
    except read.InvalidQuery as exc:
        raise HTTPException(status_code=422, detail="run_id tidak sah.") from exc
    except errors.DatabaseConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Konfigurasi MySQL belum lengkap.") from exc


# Function to recover one interrupted run if writer lock is free, because crashed workers leave running rows
def _recover_interrupted_if_idle(run_id: str) -> None:
    control.recover_idle_runs(run_id)


# Function to clean up all idle interrupted runs on service boot, because previous crashes cannot recover themselves
def _recover_all_if_idle() -> None:
    control.recover_idle_runs(ignore_unavailable=True)


# Function to turn a status record into HTTP 200/202 or 409 on month conflict
def _response_for_status(status: dict[str, Any], expected_month: str) -> JSONResponse:
    if status["month"] != expected_month:
        raise HTTPException(status_code=409, detail="run_id sudah dipakai untuk bulan lain.")
    return JSONResponse(status_code=202 if status["running"] else 200, content=status)


# Function to fetch startup receipt status for either split ingest or legacy run
def _intake_receipt(run_id: str) -> dict[str, Any] | None:
    return _status(run_id, ingest_only=True) if control.is_split_mode() else _status(run_id)


# Function to launch worker subprocess and poll MySQL until it registers or exits, because 202 must follow commit
def _spawn_worker(month: str, run_id: str) -> JSONResponse:
    worker_path = Path(__file__).resolve().parents[1] / "worker.py"
    command = [sys.executable, str(worker_path), "--month", month, "--hubnet", "--run-id", run_id]
    try:
        if os.name == "nt":
            process = subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        else:
            process = subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Worker ETL tidak dapat dijalankan.") from exc

    finished = threading.Event()

    # Function to reconcile any interrupted DB row once the worker subprocess exits
    def watch_exit() -> None:
        try:
            process.wait()
            try:
                _recover_interrupted_if_idle(run_id)
            except (mysql.connector.Error, errors.DatabaseConfigurationError, RuntimeError) as exc:
                # Log only class name to avoid exposing driver credentials
                logger.warning("Run reconciliation failed for %s (%s).", run_id, type(exc).__name__)
        finally:
            finished.set()

    # This part polls MySQL until the worker commits its running row or the process terminates
    threading.Thread(target=watch_exit, name=f"etl-watch-{run_id}", daemon=True).start()
    deadline = time.monotonic() + config.ETL_START_TIMEOUT_SECONDS
    while True:
        status = _intake_receipt(run_id)
        if status is not None:
            return _response_for_status(status, month)

        if finished.is_set():
            status = _intake_receipt(run_id)  # final check after watch_exit completes
            if status is not None:
                return _response_for_status(status, month)
            if process.returncode == 2:
                raise HTTPException(status_code=409, detail="Worker lain sedang berjalan.")
            raise HTTPException(status_code=503, detail="Worker berhenti sebelum run tercatat.")

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HTTPException(
                status_code=504,
                detail=f"Worker belum mengonfirmasi run; periksa run_id {run_id} sebelum mencoba ulang.",
            )

        finished.wait(min(0.05, remaining))   # poll every 50ms but wake right away on exit


# --- CONTROL ROUTES ---

# Function to start or reuse an idempotent ETL run for one month
@app.post("/runs")
def start_run(month: str, run_id: UUID, authorization: str | None = Header(default=None)) -> JSONResponse:
    _authenticate(authorization)
    try:
        requested_month = config.parse_month(month).strftime("%Y-%m")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Gunakan bulan YYYY-MM, misalnya 2026-08.") from exc
    canonical_id = str(run_id)
    existing = _intake_receipt(canonical_id)
    if existing is not None:
        if existing["month"] != requested_month:
            raise HTTPException(status_code=409, detail="run_id sudah dipakai untuk bulan lain.")
        if existing["status"] != "running":
            return JSONResponse(status_code=200, content=existing)
        if existing.get("ingest_status") == "completed":
            return JSONResponse(status_code=202, content=existing)
    return _spawn_worker(requested_month, canonical_id)


# Function to query exact status of one run_id at ingest or publication stage
@app.get("/runs/{run_id}")
def get_run(
    run_id: UUID,
    authorization: str | None = Header(default=None),
    stage: Literal["publication", "ingest"] = "publication",
) -> dict[str, Any]:
    _authenticate(authorization)
    canonical_id = str(run_id)
    status = _intake_receipt(canonical_id) if stage == "ingest" else _status(canonical_id)
    if status is None:
        raise HTTPException(status_code=404, detail="Run tidak ditemukan.")
    if status["running"] and (stage == "ingest" or not control.is_split_mode()):
        _recover_interrupted_if_idle(canonical_id)
        status = _intake_receipt(canonical_id) if stage == "ingest" else _status(canonical_id)
        if status is None:
            raise HTTPException(status_code=404, detail="Run tidak ditemukan.")
    return status


# --- ENTRYPOINT ---

# Function to run the private ETL control Uvicorn server from CLI
def main() -> None:
    import uvicorn

    uvicorn.run(app, host=config.ETL_LISTEN_HOST, port=config.ETL_LISTEN_PORT)


if __name__ == "__main__":
    main()
