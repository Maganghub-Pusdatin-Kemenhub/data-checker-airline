from collections.abc import Callable, Iterable
from typing import Any

import mysql.connector

from store import connection, read, source as source_store, write

# --- SOURCE INGEST & STATUS ---


# Function to delegate DB1 source intake without exposing store.source internals to worker
def ingest_source_run(
    load_records: Callable[[], Iterable[dict[str, Any]]],
    month: object,
    source: str,
    run_id: object,
    *,
    connect: Callable[[str], Any] | None = None,
    on_started: Callable[[dict[str, Any] | None], Any] | None = None,
) -> dict[str, Any]:
    return source_store.ingest_from_loader(
        load_records, month, source, run_id, connect=connect, on_started=on_started,
    )


# Function to translate DB1 source_runs state into control API format, because split mode ingests before DB2 builds
def _source_status(run_id: str, ingest_only: bool) -> dict[str, Any] | None:
    registry_run = source_store.get_run(run_id, connect=connection.connect)
    if registry_run is None:
        return None
    source_state = registry_run["status"]
    base = {"run_id": str(registry_run["run_id"]), "month": registry_run["month"]}
    if source_state == "completed" and ingest_only:
        return {
            **base, "status": "ingested", "running": False, "pct": 100,
            "fase": "Sumber tersimpan; publikasi berjalan terpisah.", "error": None, "ingest_status": "completed",
        }
    if source_state == "completed":
        if registry_run.get("payload_deleted_at") is not None:
            return {
                **base, "status": "superseded", "running": False, "pct": 100,
                "fase": "Hasil bulan ini sudah digantikan.", "error": None,
                "result_available": False, "ingest_status": "completed",
            }
        status, phase, running = "running", "Sumber tersimpan; menunggu pemeriksaan dan publikasi.", True
    elif source_state == "failed":
        status, phase, running = "failed", "Ingesti gagal.", False
    else:
        status, phase, running = "running", "Menyimpan sumber.", True
    return {
        **base, "status": status, "running": running,
        "pct": 5,                             # matches initial ingest/build progress before DB2 checkpoints
        "fase": phase, "error": registry_run.get("error"), "ingest_status": source_state,
    }


# Function to read current run status across DB2 and DB1, because control callers poll ingest or publication progress
def get_control_run_status(run_id: str, *, ingest_only: bool = False) -> dict[str, Any] | None:
    if not ingest_only:
        try:
            return read.run_status(run_id=run_id)
        except read.MissingReport:
            pass                              # source commits before the first builder checkpoint exists
        except mysql.connector.Error as exc:
            if not connection.is_transient_error(exc):
                raise
    return _source_status(run_id, ingest_only)


# --- RECOVERY & RECONCILIATION ---

# Function to fail interrupted running DB1 rows when writer lock is free, because crashed workers cannot clean up
def _recover_idle_once(run_id: str | None) -> None:
    conn = connection.connect("source")
    try:
        with write.worker_lock(conn):        # only recover when nobody holds the writer lock
            source_store.recover_interrupted(conn, run_id=run_id)
    except write.WorkerBusy:
        return
    finally:
        conn.close()


# Function to run idle interrupted recovery with optional startup tolerance, because service boot allows DB down
def recover_idle_runs(run_id: str | None = None, *, ignore_unavailable: bool = False) -> None:
    if not ignore_unavailable:
        _recover_idle_once(run_id)
        return
    try:
        _recover_idle_once(run_id)
    except (mysql.connector.Error, ValueError):
        return                                # keep API alive so callers still receive explicit 503 responses


# Function to recover idle DB1 runs and reconcile DB2 delivery receipts, because retention waits on confirmation
def reconcile_source_deliveries(*, stop_event: Any = None) -> dict[str, Any]:
    _recover_idle_once(None)                  # ignore WorkerBusy; still reconcile completed deliveries below
    return source_store.reconcile_deliveries(stop_event=stop_event)
