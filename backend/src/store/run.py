from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from datetime import date
import logging
from typing import Any

import mysql.connector
import pandas as pd

from checker.rows import CheckedRows
from etl_trace import TimedConnection, current, span
from store import connection, errors, source as source_store, write

logger = logging.getLogger(__name__)


# --- RUN SESSION ---

class RunSession:

    # Function to hold the lock-protected MySQL connection for one worker attempt
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    # Function to reject duplicate run_id or recover stale runs and create a new running row, because DB lock protects state
    def begin_run(self, month: date, source: str, run_id: str | None = None) -> str:
        if run_id is not None:
            existing = write.get_run(self._conn, run_id)
            if existing is not None:
                if existing["month"] != month.strftime("%Y-%m"):
                    raise errors.RunIdConflict("run_id sudah dipakai untuk bulan lain.")
                if existing["status"] == "running":
                    # Holding the DB lock proves no other worker owns this running row.
                    write.recover_interrupted(self._conn)
                    existing = write.get_run(self._conn, run_id)
                active_trace = current()
                if active_trace is not None:
                    active_trace.run_id = run_id
                assert existing is not None
                raise errors.RunAlreadyExists(existing)
        write.recover_interrupted(self._conn)
        active_id = write.start_run(self._conn, month, source) if run_id is None else write.start_run(self._conn, month, source, run_id)
        active_trace = current()
        if active_trace is not None:
            active_trace.run_id = active_id
        return active_id

    # Function to write live phase and progress percentage for the running attempt
    def report_progress(self, run_id: str, phase: str, pct: int) -> None:
        write.progress(self._conn, run_id, phase, pct)

    # Function to reject empty or wrong-month source frames before heavy checks start
    def validate_month(self, frame: pd.DataFrame, month: date) -> None:
        write.validate_month(frame, month)

    # Function to atomically replace prior month rows and mark this run published
    def publish_run(self, run_id: str, checked: CheckedRows, report: dict[str, Any]) -> None:
        write.publish(self._conn, run_id, checked, report)

    # Function to record only exception class name on failed attempts without letting cleanup errors mask the root cause
    def fail_run(self, run_id: str, error_name: str) -> None:
        try:
            write.fail_run(self._conn, run_id, error_name)
        except (mysql.connector.Error, OSError, RuntimeError) as cleanup_exc:
            logger.warning("Failed-run cleanup skipped (%s).", type(cleanup_exc).__name__)


# Function to open a locked MySQL worker session and guarantee connection cleanup, because GET_LOCK binds to one session
@contextmanager
def open_run_session(*, connect: Callable[..., Any] | None = None) -> Generator[RunSession, None, None]:
    with span("mysql.connect"):
        conn: Any = connection.connect() if connect is None else connect()
        if current() is not None:
            conn = TimedConnection(conn)
    try:
        with write.worker_lock(conn):
            yield RunSession(conn)
    finally:
        conn.close()


# --- SPLIT SOURCE INTAKE ---

# Function to delegate split-DB source intake without exposing store.source internals to worker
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
