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
from typing import Literal
from uuid import UUID

import config
import mysql.connector
from db import connection, read, write
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from worker import parse_month


@asynccontextmanager
async def _lifespan(_app):
    _recover_all_if_idle()
    stop = threading.Event()
    maintenance = None
    if connection.split_enabled():
        maintenance = threading.Thread(target=_source_maintenance, args=(stop,),
                                       name="source-delivery-reconciliation", daemon=True)
        maintenance.start()
    try:
        yield
    finally:
        stop.set()
        if maintenance is not None:
            maintenance.join(timeout=12)


def _source_maintenance(stop):
    """Ingest service owns DB1 retirement; accepting input never waits here."""
    from db import source as source_store
    previous_error = None
    while not stop.is_set():
        try:
            _recover_source_if_idle()
            source_store.reconcile_deliveries(stop_event=stop)
            if previous_error is not None:
                logger.info("Source delivery reconciliation recovered.")
            previous_error = None
        except (mysql.connector.Error, connection.DatabaseConfigurationError, source_store.SourceIntegrityError) as exc:
            key = (type(exc).__name__, getattr(exc, "errno", None))
            if key != previous_error:
                logger.warning("Source reconciliation deferred (%s, errno=%s).", *key)
            previous_error = key
        stop.wait(5)


def _recover_source_if_idle():
    from db import source as source_store
    source_db = connection.connect("source")
    try:
        try:
            with write.worker_lock(source_db):
                source_store.recover_interrupted(source_db)
        except write.WorkerBusy:
            return
    finally:
        source_db.close()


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


def _status(run_id, *, ingest_only=False):
    try:
        if connection.split_enabled():
            from db import source as source_store

            if not ingest_only:
                try:
                    return read.run_status(run_id=run_id)
                except read.MissingReport:
                    pass  # Source may be committed before the first builder poll.
                except mysql.connector.Error as exc:
                    if not connection.is_transient_error(exc):
                        raise
            registry_run = source_store.get_run(run_id, connect=connection.connect)
            if registry_run is None:
                return None
            source_state = registry_run["status"]
            if source_state == "metadata_only":
                legacy = registry_run["legacy_metadata"]["run"]
                return {"run_id": str(registry_run["run_id"]), "month": registry_run["month"],
                        "status": legacy["status"], "running": False, "pct": int(legacy["progress_pct"]),
                        "fase": legacy["phase"], "error": legacy["error_message"], "result_available": False,
                        "ingest_status": "metadata_only"}
            if source_state == "completed" and ingest_only:
                return {"run_id": str(registry_run["run_id"]), "month": registry_run["month"],
                        "status": "ingested", "running": False, "pct": 100,
                        "fase": "Sumber tersimpan; publikasi berjalan terpisah.",
                        "error": None, "ingest_status": "completed"}
            if source_state == "completed":
                if registry_run.get("payload_deleted_at") is not None:
                    return {"run_id": str(registry_run["run_id"]), "month": registry_run["month"],
                            "status": "superseded", "running": False, "pct": 100,
                            "fase": "Hasil bulan ini sudah digantikan.", "error": None,
                            "result_available": False, "ingest_status": "completed"}
                status = "running"
                phase = "Sumber tersimpan; menunggu pemeriksaan dan publikasi."
                pct = 5
                running = True
            elif source_state == "failed":
                status = "failed"
                phase = "Ingesti gagal."
                pct = 5
                running = False
            else:
                status = "running"
                phase = "Menyimpan sumber."
                pct = 5
                running = True
            return {
                "run_id": str(registry_run["run_id"]),
                "month": registry_run["month"],
                "status": status,
                "running": running,
                "pct": pct,
                "fase": phase,
                "error": registry_run.get("error"),
                "ingest_status": source_state,
            }
        return read.run_status(run_id=run_id)
    except read.MissingReport:
        return None
    except read.InvalidQuery as exc:
        raise HTTPException(status_code=422, detail="run_id tidak sah.") from exc
    except connection.DatabaseConfigurationError as exc:
        raise HTTPException(status_code=503, detail="Konfigurasi MySQL belum lengkap.") from exc


def _recover_interrupted_if_idle(run_id):
    """Only recover running rows after obtaining the database-wide worker lock."""
    split_mode = connection.split_enabled()
    conn = connection.connect("source") if split_mode else connection.connect()
    try:
        try:
            with write.worker_lock(conn):
                if split_mode:
                    from db import source as source_store

                    source_store.recover_interrupted(conn, run_id=run_id)
                else:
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
        conn = connection.connect("source") if split_mode else connection.connect()
        try:
            with write.worker_lock(conn):
                if split_mode:
                    from db import source as source_store

                    source_store.recover_interrupted(conn)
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


def _intake_receipt(run_id):
    """Accepting input never queries DB2; publication monitoring is separate."""
    return _status(run_id, ingest_only=True) if connection.split_enabled() else _status(run_id)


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
                    elif line.startswith(f"Ingested run: {run_id} status=ingested"):
                        signal["kind"] = "ingested"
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
        status = _intake_receipt(run_id)
        if status is not None:
            return _response_for_status(status, month)
        raise HTTPException(
            status_code=504,
            detail=f"Worker belum mengonfirmasi run; periksa run_id {run_id} sebelum mencoba ulang.",
        )

    status = _intake_receipt(run_id)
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
    existing = _intake_receipt(canonical_id)
    if existing is not None:
        if existing["month"] != requested_month:
            raise HTTPException(status_code=409, detail="run_id sudah dipakai untuk bulan lain.")
        if existing["status"] != "running":
            return JSONResponse(status_code=200, content=existing)
        if existing.get("ingest_status") == "completed":
            return JSONResponse(status_code=202, content=existing)
    return _spawn_worker(requested_month, canonical_id)


@app.get("/runs/{run_id}")
def get_run(run_id: UUID, authorization: str | None = Header(default=None),
            stage: Literal["publication", "ingest"] = "publication"):
    _authenticate(authorization)
    status = _intake_receipt(str(run_id)) if stage == "ingest" else _status(str(run_id))
    if status is None:
        raise HTTPException(status_code=404, detail="Run tidak ditemukan.")
    if status["running"] and (stage == "ingest" or not connection.split_enabled()):
        _recover_interrupted_if_idle(str(run_id))
        status = _intake_receipt(str(run_id)) if stage == "ingest" else _status(str(run_id))
        if status is None:
            raise HTTPException(status_code=404, detail="Run tidak ditemukan.")
    return status


def main():
    import uvicorn

    uvicorn.run(app, host=config.ETL_LISTEN_HOST, port=config.ETL_LISTEN_PORT)


if __name__ == "__main__":
    main()
