from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import logging
import time
from typing import Any, cast

import mysql.connector
import pandas as pd

from checker.rows import CheckedRows
import config
from etl_trace import TimedConnection, current
from store import connection, errors, recovery, source as source_store, write

# --- CONSTANTS & DATA TYPES ---

logger = logging.getLogger(__name__)
SOURCE_STATUSES = {"running", "completed", "failed", "metadata_only"}
TERMINAL_BUILD_STATUSES = {"published", "failed", "superseded"}
ACTIVE_BUILD_STATUSES = {"pending", "processing"}
RETRYABLE_ERRORS = (mysql.connector.Error, errors.WorkerBusy, OSError)


class BuilderError(RuntimeError):
    pass


@dataclass(frozen=True)
class SourceRun:
    run_id: str
    period_month: date
    source: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    record_count: int
    ingest_sequence: int
    error_message: str | None = None
    payload_deleted_at: datetime | None = None
    delivered_at: datetime | None = None
    legacy_metadata: dict[str, Any] | None = None
    delivery_metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class SourceSnapshot:
    registry: tuple[SourceRun, ...]
    candidate: SourceRun | None
    records: tuple[dict[str, Any], ...]


@dataclass
class BuildTask:
    run_id: str
    period_month: date
    source: str
    delivered_at: datetime | None
    records: tuple[dict[str, Any], ...]
    source_read_ms: float
    already_published: bool = False

    # Function to release raw JSON record objects once normalized, because checking peaks pandas memory
    def clear_records(self) -> None:
        self.records = ()


# --- SOURCE REGISTRY & SNAPSHOT HELPERS ---

# Function to validate and canonicalize a source run UUID, because corrupt registry IDs must abort builds
def _canonical_run_id(value: Any) -> str:
    try:
        return config.parse_run_id(value)
    except ValueError as exc:
        raise BuilderError("Source registry contains an invalid run_id.") from exc


# Function to validate one source_runs dict row into a typed SourceRun, because status invariants prevent bad builds
def _as_source_run(row: dict[str, Any]) -> SourceRun:
    status = str(row["status"])
    if status not in SOURCE_STATUSES:
        raise BuilderError("Source registry contains an unknown status.")
    period_month = row["period_month"]
    if not isinstance(period_month, date) or period_month.day != 1:
        raise BuilderError("Source registry contains an invalid period_month.")
    if not isinstance(row["started_at"], datetime):
        raise BuilderError("Source registry contains an invalid started_at.")
    finished_at = row["finished_at"]
    if status != "running" and not isinstance(finished_at, datetime):
        raise BuilderError("Finished source runs must have finished_at.")
    if status == "running" and finished_at is not None:
        raise BuilderError("Running source runs cannot have finished_at.")
    return SourceRun(
        run_id=_canonical_run_id(row["run_id"]), period_month=period_month, source=str(row["source"]),
        status=status, started_at=row["started_at"], finished_at=finished_at,
        record_count=int(row["record_count"]), ingest_sequence=int(row["ingest_sequence"]),
        error_message=row.get("error_message"), payload_deleted_at=row["payload_deleted_at"],
        delivered_at=row["delivered_at"],
        legacy_metadata=source_store.decode_legacy_metadata(row["legacy_metadata"]),
        delivery_metadata=source_store.decode_run_metadata(row["delivery_metadata"]),
    )


# Function to derive the monotonic ordering key for completed source runs, because newer ingest supersedes older runs
def _completion_key(run: SourceRun) -> tuple[int, str]:
    if run.finished_at is None:
        raise BuilderError("Completed source run has no finished_at.")
    if run.ingest_sequence <= 0:
        raise BuilderError("Source registry has no valid ingest sequence.")
    return run.ingest_sequence, run.run_id


# Function to load dashboard checkpoints and run statuses, because builder plans work against current DB2 state
def _read_build_state(conn: Any) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    checkpoints = write.execute(
        conn,
        "SELECT run_id,period_month,source,source_status,source_started_at,source_finished_at,"
        "source_record_count,build_status,attempts,last_error,source_sequence,migration_snapshot_id "
        "FROM builder_checkpoints",
    )
    checkpoint_map = {
        r[0]: {
            "run_id": r[0], "period_month": r[1], "source": r[2], "source_status": r[3],
            "source_started_at": r[4], "source_finished_at": r[5], "source_record_count": int(r[6]),
            "build_status": r[7], "attempts": int(r[8]), "last_error": r[9],
            "source_sequence": int(r[10]), "migration_snapshot_id": r[11],
        }
        for r in checkpoints
    }
    runs = write.execute(conn, "SELECT run_id,status,period_month,started_at,finished_at,published_at FROM runs")
    run_map = {
        r[0]: {"status": r[1], "period_month": r[2], "started_at": r[3], "finished_at": r[4], "published_at": r[5]}
        for r in runs
    }
    return checkpoint_map, run_map


# Function to choose the highest-sequence pending run across months, because one failing month cannot block others
def _choose_candidate(registry: tuple[SourceRun, ...], checkpoint_map: dict[str, dict[str, Any]]) -> SourceRun | None:
    # Pick newest pending completed run across months so one failure never starves older ones.
    by_month: dict[date, list[SourceRun]] = defaultdict(list)
    for item in registry:
        if item.status == "completed" and item.payload_deleted_at is None:
            by_month[item.period_month].append(item)
    candidates: list[SourceRun] = []
    for month_runs in by_month.values():
        for item in sorted(month_runs, key=_completion_key, reverse=True):
            checkpoint = checkpoint_map.get(item.run_id)
            state = checkpoint["build_status"] if checkpoint else _initial_build_status(item)
            if state in ACTIVE_BUILD_STATUSES:
                candidates.append(item)
                break
    return max(candidates, key=_completion_key) if candidates else None


# Function to decode one stored JSON record dict, because non-object rows indicate corrupt source payloads
def _decode_record(value: Any) -> dict[str, Any]:
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise BuilderError("Source record payload must be a JSON object.")
    raw_dict = cast(dict[Any, Any], value)
    return {str(k): v for k, v in raw_dict.items()}


# Function to detect whether DB2 needs history recovery from DB1 receipts, because blank or stale DB2 restores first
def _needs_history_restore(registry: tuple[SourceRun, ...], checkpoints: dict[str, dict[str, Any]], no_runs: bool) -> bool:
    # If DB2 got wiped while DB1 still has receipts, restore history instead of losing old published_at timestamps.
    for item in registry:
        if item.legacy_metadata is not None:
            saved = checkpoints.get(item.run_id)
            if saved is None or saved["migration_snapshot_id"] != item.legacy_metadata["migration_id"]:
                return True
    return no_runs and any(item.delivery_metadata is not None for item in registry)


# Function to read a consistent snapshot of source registry and candidate rows, because checking runs outside DB1 locks
def _source_snapshot(
    checkpoints: dict[str, dict[str, Any]],
    *,
    connect: Callable[[str], Any] = connection.connect,
    no_runs: bool = False,
) -> SourceSnapshot:
    conn: Any = connect("source_read")
    try:
        conn.start_transaction(consistent_snapshot=True, isolation_level="REPEATABLE READ", readonly=True)
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute(
                "SELECT run_id,period_month,source,status,started_at,finished_at,record_count,error_message,"
                "ingest_sequence,payload_deleted_at,delivered_at,legacy_metadata,delivery_metadata "
                "FROM source_runs ORDER BY period_month,ingest_sequence DESC"
            )
            registry = tuple(_as_source_run(row) for row in cur.fetchall())
            if _needs_history_restore(registry, checkpoints, no_runs):
                return SourceSnapshot(registry, None, ())
            candidate = _choose_candidate(registry, checkpoints)
            records: tuple[dict[str, Any], ...] = ()
            if candidate is not None:
                by_id = {item.run_id: item for item in registry}

                # Function to convert a SourceRun into the dict shape expected by payload_owner
                def reference(item: SourceRun | None) -> dict[str, Any] | None:
                    if item is None:
                        return None
                    return {
                        "run_id": item.run_id, "month": item.period_month.strftime("%Y-%m"),
                        "status": item.status, "record_count": item.record_count,
                        "payload_deleted_at": item.payload_deleted_at, "legacy_metadata": item.legacy_metadata,
                    }

                candidate_ref = reference(candidate)
                assert candidate_ref is not None

                # Function to resolve owner metadata from the already-loaded snapshot registry
                def lookup_ref(key: str) -> dict[str, Any] | None:
                    return reference(by_id.get(key))

                owner_id = source_store.payload_owner(candidate_ref, lookup_ref)
                cur.execute("SELECT row_no,payload FROM source_records WHERE run_id=%s ORDER BY row_no", (owner_id,))
                source_rows = cur.fetchall()
                if len(source_rows) != candidate.record_count or any(r["row_no"] != idx for idx, r in enumerate(source_rows, 1)):
                    raise BuilderError("Source record count does not match the completed registry row.")
                records = tuple(_decode_record(row["payload"]) for row in source_rows)
        finally:
            cur.close()
        conn.commit()  # End read transaction before CPU-heavy checking.
        return SourceSnapshot(registry, candidate, records)
    finally:
        conn.close()


# Function to pick the initial checkpoint build_status for an unseen source run, because prior deliveries start terminal
def _initial_build_status(source_run: SourceRun) -> str:
    if source_run.delivery_metadata is not None and source_run.delivery_metadata["status"] == "failed":
        return "failed"
    if source_run.status == "metadata_only" or source_run.payload_deleted_at is not None:
        if source_run.legacy_metadata and source_run.legacy_metadata["run"].get("status") == "failed":
            return "failed"
        return "superseded"
    return {"running": "waiting", "completed": "pending", "failed": "failed"}[source_run.status]


# Function to advance a checkpoint build_status from source_runs state, because terminal checkpoints never reopen
def _next_build_status(source_run: SourceRun, prior: dict[str, Any] | None) -> str:
    if prior is None:
        return _initial_build_status(source_run)
    state = str(prior["build_status"])
    if state in TERMINAL_BUILD_STATUSES:
        return state
    if source_run.status == "metadata_only" or source_run.payload_deleted_at is not None:
        return "superseded"
    if source_run.status == "failed":
        return "failed"
    if source_run.status == "completed" and state == "waiting":
        return "pending"
    if source_run.status == "running" and state == "pending":
        return "waiting"
    return state


# --- CHECKPOINT SYNC & STATE HELPERS ---

# Function to mirror active candidate progress into dashboard runs, because UI status polls the runs table
def _mirror_source_run(conn: Any, source_run: SourceRun, _build_status: str, run_map: dict[str, dict[str, Any]]) -> None:
    run_id = source_run.run_id
    current_row = run_map.get(run_id)
    if current_row is None:
        target_status = "failed" if source_run.status == "failed" else "running"
        if target_status == "failed":
            phase = "Sumber gagal"
            finished_at = source_run.finished_at
            error: str | None = "Sumber tidak menyelesaikan pengambilan bulan."
        elif source_run.status == "running":
            phase = "Menunggu sumber"
            finished_at = None
            error = None
        else:
            phase = "Menunggu pemeriksaan"
            finished_at = None
            error = None
        write.execute(
            conn,
            "INSERT INTO runs (run_id,period_month,source,status,started_at,finished_at,published_at,"
            "phase,progress_pct,error_message,schema_version,record_count) "
            "VALUES (%s,%s,%s,%s,%s,%s,NULL,%s,0,%s,%s,%s)",
            (run_id, source_run.period_month, source_run.source, target_status, source_run.started_at,
             finished_at, phase, error, config.SCHEMA_VERSION, source_run.record_count),
        )
        run_map[run_id] = {
            "status": target_status, "period_month": source_run.period_month,
            "started_at": source_run.started_at, "finished_at": finished_at, "published_at": None,
        }
        return

    if current_row["status"] in {"published", "superseded", "failed"}:
        return
    if source_run.status == "failed":
        error = "Sumber tidak menyelesaikan pengambilan bulan."
        write.execute(
            conn,
            "UPDATE runs SET status='failed',finished_at=%s,phase='Sumber gagal',error_message=%s "
            "WHERE run_id=%s AND status='running'",
            (source_run.finished_at, error, run_id),
        )
        current_row.update(status="failed", finished_at=source_run.finished_at)
        return
    phase = "Menunggu pemeriksaan" if source_run.status == "completed" else "Menunggu sumber"
    write.execute(conn, "UPDATE runs SET phase=%s,record_count=%s WHERE run_id=%s AND status='running'", (phase, source_run.record_count, run_id))


# Function to upsert source_runs states into builder_checkpoints, because builder tracks progress per run_id
def _sync_registry(conn: Any, registry: tuple[SourceRun, ...], checkpoint_map: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    for item in registry:
        prior = checkpoint_map.get(item.run_id)
        if prior is not None and prior["source_sequence"] != item.ingest_sequence:
            raise BuilderError("Source run identity was reused with a different ingest sequence.")
        state = _next_build_status(item, prior)
        if item.error_message is not None:
            last_error = item.error_message
        elif prior is not None:
            last_error = prior["last_error"]
        else:
            last_error = None
        values: dict[str, Any] = {
            "period_month": item.period_month, "source": item.source, "source_status": item.status,
            "source_started_at": item.started_at, "source_finished_at": item.finished_at,
            "source_record_count": item.record_count, "build_status": state,
            "last_error": last_error,
        }
        params = tuple(values.values())
        if prior is None:
            write.execute(
                conn,
                "INSERT INTO builder_checkpoints (run_id,period_month,source,source_status,source_started_at,"
                "source_finished_at,source_record_count,build_status,attempts,last_error,source_sequence) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s)",
                (item.run_id, *params, item.ingest_sequence),
            )
        else:
            write.execute(
                conn,
                "UPDATE builder_checkpoints SET period_month=%s,source=%s,source_status=%s,source_started_at=%s,"
                "source_finished_at=%s,source_record_count=%s,build_status=%s,last_error=%s,"
                "updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s",
                (*params, item.run_id),
            )
        checkpoint_map[item.run_id] = {
            **values, "run_id": item.run_id, "attempts": int(prior["attempts"]) if prior else 0,
            "source_sequence": item.ingest_sequence, "migration_snapshot_id": prior["migration_snapshot_id"] if prior else None,
        }
    return checkpoint_map


# Function to mark one superseded checkpoint and fail any mirrored running row, because newer runs preempt it
def _supersede_checkpoint(conn: Any, run_id: str, checkpoint: dict[str, Any], reason: str, run_map: dict[str, dict[str, Any]]) -> None:
    write.execute(
        conn,
        "UPDATE builder_checkpoints SET build_status='superseded',last_error=%s,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s",
        (reason, run_id),
    )
    checkpoint["build_status"] = "superseded"
    checkpoint["last_error"] = reason
    existing = run_map.get(run_id)
    if existing and existing["status"] == "running":
        write.execute(
            conn,
            "UPDATE runs SET status='failed',finished_at=UTC_TIMESTAMP(6),"
            "phase='Pengolahan terputus; sumber baru dipilih',error_message='InterruptedBuild' "
            "WHERE run_id=%s AND status='running'",
            (run_id,),
        )
        existing["status"] = "failed"


# Function to mark same-month runs older than a cutoff as superseded, because superseded builds never publish late
def _supersede_older(conn: Any, target_month: date, cutoff_key: tuple[int, str], reason: str,
                     checkpoint_map: dict[str, dict[str, Any]], run_map: dict[str, dict[str, Any]], *, inclusive: bool) -> None:
    for run_id, cp in checkpoint_map.items():
        if cp["period_month"] != target_month or cp["source_status"] != "completed":
            continue
        if cp["build_status"] not in ACTIVE_BUILD_STATUSES or cp["source_finished_at"] is None:
            continue
        key = (cp["source_sequence"], run_id)
        if (key <= cutoff_key) if inclusive else (key < cutoff_key):
            _supersede_checkpoint(conn, run_id, cp, reason, run_map)


# Function to supersede any active run older than an already-published run for that month
def _mark_stale_runs(conn: Any, checkpoint_map: dict[str, dict[str, Any]], run_map: dict[str, dict[str, Any]]) -> None:
    published_by_month: dict[date, tuple[int, str]] = {}
    for run_id, cp in checkpoint_map.items():
        if cp["build_status"] == "published" and cp["source_finished_at"] is not None:
            key = (cp["source_sequence"], run_id)
            month = cp["period_month"]
            if month not in published_by_month or key > published_by_month[month]:
                published_by_month[month] = key
    reason = "Run sumber selesai sebelum hasil yang sudah terbit."
    for month, cutoff_key in published_by_month.items():
        _supersede_older(conn, month, cutoff_key, reason, checkpoint_map, run_map, inclusive=True)


# Function to increment attempt counter and mark a checkpoint processing, because progress updates follow commit
def _mark_processing(conn: Any, source_run: SourceRun, checkpoint_map: dict[str, dict[str, Any]]) -> None:
    prior = checkpoint_map[source_run.run_id]
    write.execute(conn, "UPDATE builder_checkpoints SET build_status='processing',attempts=attempts+1,last_error=NULL,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s", (source_run.run_id,))
    write.execute(conn, "UPDATE runs SET phase='Memeriksa hasil sumber',progress_pct=5 WHERE run_id=%s AND status='running'", (source_run.run_id,))
    prior["build_status"] = "processing"
    prior["attempts"] = int(prior["attempts"]) + 1
    prior["last_error"] = None


# Function to mark the checkpoint published and retire older pending runs in that month
def _mark_published(conn: Any, source_run: SourceRun, checkpoint_map: dict[str, dict[str, Any]], run_map: dict[str, dict[str, Any]]) -> None:
    write.execute(conn, "UPDATE builder_checkpoints SET build_status='published',last_error=NULL,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s", (source_run.run_id,))
    checkpoint_map[source_run.run_id]["build_status"] = "published"
    checkpoint_map[source_run.run_id]["last_error"] = None
    if source_run.run_id in run_map:
        run_map[source_run.run_id]["status"] = "published"
    _supersede_older(
        conn, source_run.period_month, _completion_key(source_run),
        "Run sumber yang lebih lama dilewati sebelum publikasi hasil terbaru.",
        checkpoint_map, run_map, inclusive=False,
    )


# Function to record terminal build failure on both runs and checkpoints, because bad data should not loop forever
def _mark_failed(conn: Any, source_run: SourceRun, checkpoint_map: dict[str, dict[str, Any]], run_map: dict[str, dict[str, Any]], error: Exception) -> None:
    error_name = type(error).__name__[:255]
    current_row = run_map.get(source_run.run_id)
    if current_row and current_row["status"] == "running":
        write.fail_run(conn, source_run.run_id, error_name)
    write.execute(conn, "UPDATE builder_checkpoints SET build_status='failed',last_error=%s,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s", (error_name, source_run.run_id))
    checkpoint_map[source_run.run_id]["build_status"] = "failed"
    checkpoint_map[source_run.run_id]["last_error"] = error_name
    if source_run.run_id in run_map and run_map[source_run.run_id]["status"] == "running":
        run_map[source_run.run_id].update(status="failed", finished_at=datetime.now(timezone.utc).replace(tzinfo=None))


# Function to sync checkpoints when the target run already reached terminal state in runs
def _reconcile_terminal_target(dashboard: Any, candidate: SourceRun, checkpoint: dict[str, Any], target: dict[str, Any] | None) -> tuple[bool, str | None]:
    if target and target["status"] in {"published", "superseded", "failed"}:
        new_status = str(target["status"])
        checkpoint["build_status"] = new_status
        write.execute(dashboard, "UPDATE builder_checkpoints SET build_status=%s,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s", (new_status, candidate.run_id))
        dashboard.commit()
        return True, (candidate.run_id if new_status == "published" else None)
    if checkpoint["build_status"] not in ACTIVE_BUILD_STATUSES:
        dashboard.commit()
        return True, None
    return False, None


# --- BUILD SESSION ---

class BuildSession:

    # Function to store session connections, checkpoints, and DB1 snapshot state under worker_lock
    def __init__(
        self,
        dashboard: Any,
        connect: Callable[[str], Any],
        checkpoint_map: dict[str, dict[str, Any]],
        run_map: dict[str, dict[str, Any]],
        snapshot: SourceSnapshot,
        source_read_ms: float,
    ) -> None:
        self._dashboard = dashboard
        self._connect = connect
        self._checkpoint_map = checkpoint_map
        self._run_map = run_map
        self._snapshot = snapshot
        self._source_read_ms = source_read_ms
        self._claimed_run: SourceRun | None = None
        self._timed: TimedConnection | None = None

    # Function to return a traced DB2 proxy when Trace is active, because batch counters span publish steps
    def _conn(self) -> Any:
        if current() is None:
            return self._dashboard
        if self._timed is None:
            self._timed = TimedConnection(self._dashboard)
        return self._timed

    # Function to restore empty or unmigrated DB2 from DB1 history when needed, reusing the taken DB1 snapshot
    def restore_history_if_needed(self) -> bool:
        if not _needs_history_restore(self._snapshot.registry, self._checkpoint_map, not self._run_map):
            return False
        recovery.restore_history(self._dashboard, connect=self._connect)
        return True

    # Function to sync checkpoints and claim the next pending build run, because DB2 tracks claim before checking
    def claim_next_build(self) -> BuildTask | None:
        _sync_registry(self._dashboard, self._snapshot.registry, self._checkpoint_map)
        _mark_stale_runs(self._dashboard, self._checkpoint_map, self._run_map)
        candidate = self._snapshot.candidate
        if candidate is None:
            self._dashboard.commit()
            return None

        handled, outcome = _reconcile_terminal_target(
            self._dashboard, candidate, self._checkpoint_map[candidate.run_id], self._run_map.get(candidate.run_id),
        )
        if handled:
            if outcome is None:
                return None
            return BuildTask(
                run_id=outcome, period_month=candidate.period_month, source=candidate.source,
                delivered_at=candidate.delivered_at, records=(), source_read_ms=self._source_read_ms,
                already_published=True,
            )

        _mirror_source_run(self._dashboard, candidate, self._checkpoint_map[candidate.run_id]["build_status"], self._run_map)
        _mark_processing(self._dashboard, candidate, self._checkpoint_map)
        self._dashboard.commit()

        self._claimed_run = candidate
        task = BuildTask(
            run_id=candidate.run_id, period_month=candidate.period_month, source=candidate.source,
            delivered_at=candidate.delivered_at, records=self._snapshot.records, source_read_ms=self._source_read_ms,
        )
        self._snapshot = SourceSnapshot((), None, ())  # release duplicate reference before checking
        return task

    # Function to verify normalized dataframe dates match the target month, because cross-month inputs fail before check
    def validate_month(self, frame: pd.DataFrame, month: date) -> None:
        write.validate_month(frame, month)

    # Function to update progress on the mirrored DB2 run row, because status polling shows live build progress
    def report_progress(self, run_id: str, phase: str, pct: int) -> None:
        write.progress(self._conn(), run_id, phase, pct)

    # Function to atomically publish DB2 results and mark the checkpoint published, because readers expect all-or-nothing commit
    def publish_build(self, task: BuildTask, checked: CheckedRows, report: dict[str, Any]) -> None:
        if self._claimed_run is None or self._claimed_run.run_id != task.run_id:
            raise BuilderError("Build task was not claimed on this session.")
        conn = self._conn()
        write.publish(
            conn, task.run_id, checked, report,
            include_source=False, include_detail_tables=False, restore_published_at=task.delivered_at,
        )
        _mark_published(conn, self._claimed_run, self._checkpoint_map, self._run_map)
        conn.commit()

    # Function to roll back transient DB faults or permanently fail the claimed build, because class-name logs hide secrets
    def fail_build(self, task: BuildTask, exc: Exception) -> None:
        if connection.is_transient_error(exc):
            self._dashboard.rollback()
            raise
        if self._claimed_run is None or self._claimed_run.run_id != task.run_id:
            raise BuilderError("Build task was not claimed on this session.")
        logger.warning("Builder failed run %s (%s).", task.run_id, type(exc).__name__)
        _mark_failed(self._dashboard, self._claimed_run, self._checkpoint_map, self._run_map, exc)
        self._dashboard.commit()


# Function to open a locked DB2 build session paired with one consistent DB1 snapshot, because build steps share one lock
@contextmanager
def open_build_session(*, connect: Callable[[str], Any] | None = None) -> Generator[BuildSession, None, None]:
    connector = connection.connect if connect is None else connect
    dashboard: Any = connector("dashboard_writer")
    try:
        with write.worker_lock(dashboard):
            # Pull current DB2 state and one consistent DB1 snapshot before selecting or restoring work.
            checkpoint_map, run_map = _read_build_state(dashboard)
            source_started = time.perf_counter()
            snapshot = _source_snapshot(checkpoint_map, connect=connector, no_runs=not run_map)
            source_read_ms = (time.perf_counter() - source_started) * 1000
            yield BuildSession(dashboard, connector, checkpoint_map, run_map, snapshot, source_read_ms)
    finally:
        dashboard.close()
