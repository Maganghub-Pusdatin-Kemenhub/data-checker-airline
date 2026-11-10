"""Private HTTP control plane for starting and tracking one-shot ETL workers."""

import logging
import os
import secrets
import subprocess
import sys
import threading
from argparse import ArgumentTypeError
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import mysql.connector
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

import config
from db import connection, read, split, write
from worker import parse_month


@asynccontextmanager
async def _lifespan(_app):
    _recover_all_if_idle()
    yield


app = FastAPI(title="Data Checker Airline ETL Control", version="1.0", lifespan=_lifespan)
logger = logging.getLogger(__name__)


@app.exception_handler(mysql.connector.Error)
async def mysql_unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": "MySQL tidak tersedia."})


@app.exception_handler(connection.DatabaseConfigurationError)
async def mysql_configuration_unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": "Konfigurasi MySQL belum lengkap."})


def _authenticate(authorization):
    expected = config.ETL_CONTROL_TOKEN
    if not expected:
        raise HTTPException(status_code=503, detail="Token layanan ETL belum dikonfigurasi.")
    if not isinstance(authorization, str):
        raise HTTPException(
            status_code=401,
            detail="Autentikasi diperlukan.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    scheme, separator, supplied = authorization.partition(" ")
    if (not separator or scheme.lower() != "bearer"
            or not secrets.compare_digest(supplied, expected)):
        raise HTTPException(
            status_code=401,
            detail="Autentikasi ditolak.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _status(run_id):
    try:
        return read.run_status(run_id=run_id)
    except read.MissingReport:
        return None
    except read.InvalidQuery as exc:
        raise HTTPException(status_code=422, detail="run_id tidak sah.") from exc
    except connection.DatabaseConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Konfigurasi MySQL belum lengkap.") from exc


def _recover_interrupted_if_idle(run_id):
    """Only recover running rows after obtaining the database-wide worker lock."""
    if connection.split_enabled():
        _recover_all_if_idle()
        return
    conn = connection.connect()
    try:
        try:
            with write.worker_lock(conn):
                existing = write.get_run(conn, run_id)
                if existing is not None and existing["status"] == "running":
                    write.recover_interrupted(conn)
        except write.WorkerBusy:
            return
    finally:
        conn.close()


def _recover_all_if_idle():
    """On service restart, mark abandoned running rows only if no worker owns the lock."""
    conn = None
    try:
        split_mode = connection.split_enabled()
        conn = connection.connect("check") if split_mode else connection.connect()
        try:
            with write.worker_lock(conn):
                if split_mode:
                    split.reconcile_abandoned(conn)
                else:
                    write.recover_interrupted(conn)
        except write.WorkerBusy:
            return
    except (mysql.connector.Error, ValueError):
        # The API remains available to report MySQL failure when a request arrives.
        return
    finally:
        if conn is not None:
            conn.close()


def _response_for_status(status, expected_month):
    if status["month"] != expected_month:
        raise HTTPException(status_code=409, detail="run_id sudah dipakai untuk bulan lain.")
    return JSONResponse(status_code=202 if status["running"] else 200, content=status)


def _spawn_worker(month, run_id):
    worker_path = Path(__file__).resolve().parents[1] / "worker.py"
    command = [
        sys.executable,
        str(worker_path),
        "--month", month,
        "--hubnet",
        "--run-id", run_id,
    ]
    options = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    try:
        process = subprocess.Popen(command, **options)
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Worker ETL tidak dapat dijalankan.") from exc

    event = threading.Event()
    finished = threading.Event()
    signal = {"kind": None}

    def drain_output():
        try:
            if process.stdout is not None:
                for line in process.stdout:
                    line = line.strip()
                    if line == f"Started run: {run_id}":
                        signal["kind"] = "started"
                        event.set()
                    elif line.startswith(f"Existing run: {run_id} status="):
                        signal["kind"] = "existing"
                        event.set()
        finally:
            process.wait()
            finished.set()
            try:
                _recover_interrupted_if_idle(run_id)
            except (mysql.connector.Error, connection.DatabaseConfigurationError, RuntimeError) as exc:
                # Log only the exception class; driver messages can contain connection details.
                logger.warning("Run reconciliation failed for %s (%s).", run_id, type(exc).__name__)
            event.set()

    threading.Thread(target=drain_output, name=f"etl-output-{run_id}", daemon=True).start()
    if not event.wait(config.ETL_START_TIMEOUT_SECONDS):
        status = _status(run_id)
        if status is not None:
            return _response_for_status(status, month)
        raise HTTPException(
            status_code=504,
            detail=f"Worker belum mengonfirmasi run; periksa run_id {run_id} sebelum mencoba ulang.",
        )

    status = _status(run_id)
    if status is not None:
        return _response_for_status(status, month)
    if finished.is_set() and process.returncode == 2:
        raise HTTPException(status_code=409, detail="Worker lain sedang berjalan.")
    if signal["kind"] == "started":
        raise HTTPException(status_code=503, detail="Status run belum dapat dibaca dari MySQL.")
    raise HTTPException(status_code=503, detail="Worker berhenti sebelum run tercatat.")


@app.post("/runs")
def start_run(
    month: str,
    run_id: UUID,
    authorization: str | None = Header(default=None),
):
    _authenticate(authorization)
    try:
        requested_month = parse_month(month).strftime("%Y-%m")
    except ArgumentTypeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    canonical_id = str(run_id)
    existing = _status(canonical_id)
    if existing is not None:
        if existing["month"] != requested_month:
            raise HTTPException(status_code=409, detail="run_id sudah dipakai untuk bulan lain.")
        if existing["status"] != "running":
            return JSONResponse(status_code=200, content=existing)
    return _spawn_worker(requested_month, canonical_id)


@app.get("/runs/{run_id}")
def get_run(run_id: UUID, authorization: str | None = Header(default=None)):
    _authenticate(authorization)
    status = _status(str(run_id))
    if status is None:
        raise HTTPException(status_code=404, detail="Run tidak ditemukan.")
    if status["running"]:
        _recover_interrupted_if_idle(str(run_id))
        status = _status(str(run_id))
        if status is None:
            raise HTTPException(status_code=404, detail="Run tidak ditemukan.")
    return status


def main():
    import uvicorn

    uvicorn.run(app, host=config.ETL_LISTEN_HOST, port=config.ETL_LISTEN_PORT)


if __name__ == "__main__":
    main()
