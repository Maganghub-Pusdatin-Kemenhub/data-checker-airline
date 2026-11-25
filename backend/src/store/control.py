from typing import Any

import mysql.connector

from store import connection, read, source as source_store, write

# --- TOPOLOGY & STATUS ---


# Function to report whether split DB1/DB2 mode is configured, because control behavior differs in split mode
def is_split_mode() -> bool:
    return connection.split_enabled()


# Function to translate DB1 source_runs state into control API format, because split mode ingests before DB2 builds
def _split_source_status(run_id: str, ingest_only: bool) -> dict[str, Any] | None:
    registry_run = source_store.get_run(run_id, connect=connection.connect)
    if registry_run is None:
        return None
    source_state = registry_run["status"]
    base = {"run_id": str(registry_run["run_id"]), "month": registry_run["month"]}
    if source_state == "metadata_only":
        legacy = registry_run["legacy_metadata"]["run"]
        return {
            **base, "status": legacy["status"], "running": False, "pct": int(legacy["progress_pct"]),
            "fase": legacy["phase"], "error": legacy["error_message"], "result_available": False,
            "ingest_status": "metadata_only",
        }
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
        **base, "status": status, "running": running, "pct": 5, "fase": phase,
        "error": registry_run.get("error"), "ingest_status": source_state,
    }


# Function to read current run status across DB2 and DB1, because control callers poll ingest or publication progress
def get_control_run_status(run_id: str, *, ingest_only: bool = False) -> dict[str, Any] | None:
    if connection.split_enabled():
        if not ingest_only:
            try:
                return read.run_status(run_id=run_id)
            except read.MissingReport:
                pass                          # source commits before the first builder checkpoint exists
            except mysql.connector.Error as exc:
                if not connection.is_transient_error(exc):
                    raise
        return _split_source_status(run_id, ingest_only)
    try:
        return read.run_status(run_id=run_id)
    except read.MissingReport:
        return None


# --- RECOVERY & RECONCILIATION ---

# Function to fail interrupted running rows when writer lock is free, because crashed workers cannot clean up
def _recover_idle_once(run_id: str | None) -> None:
    split_mode = connection.split_enabled()
    conn = connection.connect("source") if split_mode else connection.connect()
    try:
        try:
            with write.worker_lock(conn):    # only recover when nobody holds the writer lock
                if split_mode:
                    if run_id is not None:
                        source_store.recover_interrupted(conn, run_id=run_id)
                    else:
                        source_store.recover_interrupted(conn)
                elif run_id is not None:
                    existing = write.get_run(conn, run_id)
                    if existing is not None and existing["status"] == "running":
                        write.recover_interrupted(conn)
                else:
                    write.recover_interrupted(conn)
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
    source_db = connection.connect("source")
    try:
        try:
            with write.worker_lock(source_db):
                source_store.recover_interrupted(source_db)
        except write.WorkerBusy:
            pass                              # active ingest owns lock; still reconcile completed deliveries below
    finally:
        source_db.close()
    return source_store.reconcile_deliveries(stop_event=stop_event)
