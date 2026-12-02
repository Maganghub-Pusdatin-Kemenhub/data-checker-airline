from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from datetime import datetime
import json
import logging
import time
from typing import Any, cast

import mysql.connector
import pandas as pd

from checker.rows import CheckedRows
import config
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
        self.records = ()                # free raw dicts before checking runs


# --- SOURCE REGISTRY & SNAPSHOT HELPERS ---

# Function to validate one source_runs dict row into a typed SourceRun, because status invariants prevent bad builds
def _as_source_run(row: dict[str, Any]) -> SourceRun:
    # This part validates registry invariants, because bad IDs or timestamps corrupt build ordering
    try:
        run_id = config.parse_run_id(row["run_id"])
    except ValueError as exc:
        raise BuilderError("Source registry contains an invalid run_id.") from exc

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

    # This part builds the immutable SourceRun, because downstream checks expect typed dates and metadata
    return SourceRun(
        run_id=run_id, period_month=period_month, source=str(row["source"]),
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
def _read_build_state(conn: Any) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    cp_rows = write.execute(
        conn,
        "SELECT run_id,period_month,source_status,source_finished_at,build_status,"
        "last_error,source_sequence,migration_snapshot_id FROM builder_checkpoints",
    )
    checkpoint_map = {
        r[0]: {
            "period_month": r[1], "source_status": r[2], "source_finished_at": r[3],
            "build_status": r[4], "last_error": r[5],
            "source_sequence": int(r[6]), "migration_snapshot_id": r[7],
        }
        for r in cp_rows
    }

    run_rows = write.execute(conn, "SELECT run_id,status FROM runs")
    run_map = {r[0]: str(r[1]) for r in run_rows}
    return checkpoint_map, run_map


# Function to advance a checkpoint build_status from source_runs state, because terminal checkpoints never reopen
def _next_build_status(source_run: SourceRun, prior: dict[str, Any] | None) -> str:
    if prior is None:
        if source_run.delivery_metadata is not None and source_run.delivery_metadata["status"] == "failed":
            return "failed"
        if source_run.status == "metadata_only" or source_run.payload_deleted_at is not None:
            if source_run.legacy_metadata and source_run.legacy_metadata["run"].get("status") == "failed":
                return "failed"
            return "superseded"
        return {"running": "waiting", "completed": "pending", "failed": "failed"}[source_run.status]

    state = str(prior["build_status"])
    if state in TERMINAL_BUILD_STATUSES:  # terminal states stay locked forever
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


# Function to choose the highest-sequence pending run across months, because one failing month cannot block others
def _choose_candidate(registry: tuple[SourceRun, ...], checkpoint_map: dict[str, dict[str, Any]]) -> SourceRun | None:
    by_month: dict[date, list[SourceRun]] = defaultdict(list)
    for item in registry:
        if item.status == "completed" and item.payload_deleted_at is None:  # skip incomplete or purged runs
            by_month[item.period_month].append(item)

    candidates: list[SourceRun] = []
    for month_runs in by_month.values():
        for item in sorted(month_runs, key=_completion_key, reverse=True):
            checkpoint = checkpoint_map.get(item.run_id)
            state = checkpoint["build_status"] if checkpoint else _next_build_status(item, None)
            if state in ACTIVE_BUILD_STATUSES:
                candidates.append(item)
                break                    # pick only the newest active run per month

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
        # This part starts a consistent read-only DB1 snapshot, because registry and payloads must agree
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

            # This part fetches and verifies payloads for the chosen candidate, because corrupt counts abort early
            candidate = _choose_candidate(registry, checkpoints)
            records: tuple[dict[str, Any], ...] = ()
            if candidate is not None:
                by_id = {item.run_id: item for item in registry}

                def ref(item: SourceRun | None) -> dict[str, Any] | None:
                    if item is None:
                        return None
                    return {
                        "run_id": item.run_id, "month": item.period_month.strftime("%Y-%m"),
                        "status": item.status, "record_count": item.record_count,
                        "payload_deleted_at": item.payload_deleted_at, "legacy_metadata": item.legacy_metadata,
                    }

                def lookup_ref(key: str) -> dict[str, Any] | None:
                    return ref(by_id.get(key))

                owner_id = source_store.payload_owner(cast(dict[str, Any], ref(candidate)), lookup_ref)
                cur.execute("SELECT row_no,payload FROM source_records WHERE run_id=%s ORDER BY row_no", (owner_id,))
                source_rows = cur.fetchall()

                if len(source_rows) != candidate.record_count:
                    raise BuilderError("Source record count does not match the completed registry row.")
                has_row_gap = any(r["row_no"] != idx for idx, r in enumerate(source_rows, 1))
                if has_row_gap:
                    raise BuilderError("Source record count does not match the completed registry row.")

                records = tuple(_decode_record(row["payload"]) for row in source_rows)
        finally:
            cur.close()

        conn.commit()                    # end read transaction before CPU-heavy checking
        return SourceSnapshot(registry, candidate, records)
    finally:
        conn.close()


# --- CHECKPOINT SYNC & SQL HELPERS ---

# Function to upsert source_runs states into builder_checkpoints, because builder tracks progress per run_id
def _sync_registry(conn: Any, registry: tuple[SourceRun, ...], checkpoint_map: dict[str, dict[str, Any]]) -> None:
    for item in registry:
        prior = checkpoint_map.get(item.run_id)
        if prior is not None and prior["source_sequence"] != item.ingest_sequence:
            raise BuilderError("Source run identity was reused with a different ingest sequence.")

        # This part computes next state and upserts the checkpoint row in one query
        state = _next_build_status(item, prior)
        last_error = item.error_message if item.error_message is not None else (prior["last_error"] if prior else None)

        write.execute(
            conn,
            "INSERT INTO builder_checkpoints (run_id,period_month,source,source_status,source_started_at,"
            "source_finished_at,source_record_count,build_status,attempts,last_error,source_sequence) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s) AS new_cp ON DUPLICATE KEY UPDATE "
            "period_month=new_cp.period_month,source=new_cp.source,source_status=new_cp.source_status,"
            "source_started_at=new_cp.source_started_at,source_finished_at=new_cp.source_finished_at,"
            "source_record_count=new_cp.source_record_count,build_status=new_cp.build_status,"
            "last_error=new_cp.last_error,updated_at=UTC_TIMESTAMP(6)",
            (
                item.run_id, item.period_month, item.source, item.status, item.started_at,
                item.finished_at, item.record_count, state, last_error, item.ingest_sequence,
            ),
        )
        checkpoint_map[item.run_id] = {
            "period_month": item.period_month, "source_status": item.status,
            "source_finished_at": item.finished_at, "build_status": state, "last_error": last_error,
            "source_sequence": item.ingest_sequence,
            "migration_snapshot_id": prior["migration_snapshot_id"] if prior else None,
        }


# Function to mark same-month runs older than a cutoff as superseded in SQL, because bulk updates avoid per-row loops
def _supersede_older(conn: Any, target_month: date, cutoff_key: tuple[int, str], reason: str, *, inclusive: bool) -> None:
    cutoff_seq, cutoff_id = cutoff_key
    id_op = "<=" if inclusive else "<"
    cutoff_filter = f"(bc.source_sequence < %s OR (bc.source_sequence = %s AND bc.run_id {id_op} %s))"

    # This part fails mirrored running rows first, because the join still needs active checkpoint statuses
    write.execute(
        conn,
        "UPDATE runs r JOIN builder_checkpoints bc ON bc.run_id = r.run_id "
        "SET r.status='failed',r.finished_at=UTC_TIMESTAMP(6),"
        "r.phase='Pengolahan terputus; sumber baru dipilih',r.error_message='InterruptedBuild' "
        "WHERE r.status='running' AND bc.period_month=%s AND bc.source_status='completed' "
        "AND bc.build_status IN ('pending','processing') AND bc.source_finished_at IS NOT NULL "
        f"AND {cutoff_filter}",
        (target_month, cutoff_seq, cutoff_seq, cutoff_id),
    )

    # This part retires the matching checkpoints in bulk, because superseded builds never publish late
    write.execute(
        conn,
        "UPDATE builder_checkpoints bc "
        "SET bc.build_status='superseded',bc.last_error=%s,bc.updated_at=UTC_TIMESTAMP(6) "
        "WHERE bc.period_month=%s AND bc.source_status='completed' "
        "AND bc.build_status IN ('pending','processing') AND bc.source_finished_at IS NOT NULL "
        f"AND {cutoff_filter}",
        (reason, target_month, cutoff_seq, cutoff_seq, cutoff_id),
    )


# Function to supersede active runs older than a published run for that month, because stale data cannot publish
def _mark_stale_runs(conn: Any, checkpoint_map: dict[str, dict[str, Any]]) -> bool:
    published_by_month: dict[date, tuple[int, str]] = {}
    active_months: set[date] = set()

    for run_id, cp in checkpoint_map.items():
        if cp["source_finished_at"] is None:
            continue
        if cp["build_status"] == "published":
            key = (cp["source_sequence"], run_id)
            month = cp["period_month"]
            if month not in published_by_month or key > published_by_month[month]:
                published_by_month[month] = key
        elif cp["source_status"] == "completed" and cp["build_status"] in ACTIVE_BUILD_STATUSES:
            active_months.add(cp["period_month"])

    reason = "Run sumber selesai sebelum hasil yang sudah terbit."
    updated = False
    for month, cutoff_key in published_by_month.items():
        if month in active_months:        # skip months with no active runs to retire
            _supersede_older(conn, month, cutoff_key, reason, inclusive=True)
            updated = True

    return updated


# --- BUILD SESSION ---

class BuildSession:

    # Function to store session connections, checkpoints, and DB1 snapshot state under worker_lock
    def __init__(
        self, dashboard: Any, connect: Callable[[str], Any],
        checkpoint_map: dict[str, dict[str, Any]], run_map: dict[str, str],
        snapshot: SourceSnapshot, source_read_ms: float,
    ) -> None:
        self._dashboard = dashboard
        self._connect = connect
        self._checkpoint_map = checkpoint_map
        self._run_map = run_map
        self._snapshot = snapshot
        self._source_read_ms = source_read_ms
        self._claimed_run: SourceRun | None = None

    # Function to restore empty or unmigrated DB2 from DB1 history when needed, reusing the taken DB1 snapshot
    def restore_history_if_needed(self) -> bool:
        if not _needs_history_restore(self._snapshot.registry, self._checkpoint_map, not self._run_map):
            return False

        recovery.restore_history(self._dashboard, connect=self._connect)
        return True

    # Function to sync checkpoints and claim the next pending build run, because DB2 tracks claim before checking
    def claim_next_build(self) -> BuildTask | None:
        # This part syncs registry state and retires stale runs before picking work
        _sync_registry(self._dashboard, self._snapshot.registry, self._checkpoint_map)
        if _mark_stale_runs(self._dashboard, self._checkpoint_map):
            self._checkpoint_map, self._run_map = _read_build_state(self._dashboard)

        candidate = self._snapshot.candidate
        if candidate is None:
            self._dashboard.commit()
            return None

        # This part skips or reconciles runs already finalized in DB2, because terminal runs never re-check
        checkpoint = self._checkpoint_map[candidate.run_id]
        target_status = self._run_map.get(candidate.run_id)
        if target_status in TERMINAL_BUILD_STATUSES:
            checkpoint["build_status"] = target_status
            write.execute(
                self._dashboard,
                "UPDATE builder_checkpoints SET build_status=%s,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s",
                (target_status, candidate.run_id),
            )
            self._dashboard.commit()
            if target_status != "published":
                return None
            return BuildTask(
                run_id=candidate.run_id, period_month=candidate.period_month, source=candidate.source,
                delivered_at=candidate.delivered_at, records=(), source_read_ms=self._source_read_ms,
                already_published=True,
            )

        if checkpoint["build_status"] not in ACTIVE_BUILD_STATUSES:
            self._dashboard.commit()
            return None

        # This part mirrors the claimed run into DB2 runs and marks the checkpoint processing
        if candidate.run_id not in self._run_map:
            write.execute(
                self._dashboard,
                "INSERT INTO runs (run_id,period_month,source,status,started_at,finished_at,published_at,"
                "phase,progress_pct,error_message,schema_version,record_count) "
                "VALUES (%s,%s,%s,'running',%s,NULL,NULL,'Memeriksa hasil sumber',5,NULL,%s,%s)",
                (candidate.run_id, candidate.period_month, candidate.source, candidate.started_at, config.SCHEMA_VERSION, candidate.record_count),
            )
            self._run_map[candidate.run_id] = "running"
        else:
            write.execute(
                self._dashboard,
                "UPDATE runs SET phase='Memeriksa hasil sumber',progress_pct=5,record_count=%s "
                "WHERE run_id=%s AND status='running'",
                (candidate.record_count, candidate.run_id),
            )

        write.execute(
            self._dashboard,
            "UPDATE builder_checkpoints SET build_status='processing',attempts=attempts+1,last_error=NULL,"
            "updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s",
            (candidate.run_id,),
        )
        checkpoint["build_status"] = "processing"
        checkpoint["last_error"] = None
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
        write.progress(self._dashboard, run_id, phase, pct)

    # Function to atomically publish DB2 results and mark the checkpoint published, because readers expect all-or-nothing commit
    def publish_build(self, task: BuildTask, checked: CheckedRows, report: dict[str, Any]) -> None:
        if self._claimed_run is None or self._claimed_run.run_id != task.run_id:
            raise BuilderError("Build task was not claimed on this session.")

        write.publish(
            self._dashboard, task.run_id, checked, report,
            include_source=False, include_detail_tables=False, restore_published_at=task.delivered_at,
        )
        write.execute(
            self._dashboard,
            "UPDATE builder_checkpoints SET build_status='published',last_error=NULL,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s",
            (task.run_id,),
        )
        self._checkpoint_map[task.run_id]["build_status"] = "published"
        self._checkpoint_map[task.run_id]["last_error"] = None
        if task.run_id in self._run_map:
            self._run_map[task.run_id] = "published"

        _supersede_older(
            self._dashboard, self._claimed_run.period_month, _completion_key(self._claimed_run),
            "Run sumber yang lebih lama dilewati sebelum publikasi hasil terbaru.", inclusive=False,
        )
        self._dashboard.commit()         # commit report and checkpoint together

    # Function to roll back transient DB faults or permanently fail the claimed build, because class-name logs hide secrets
    def fail_build(self, task: BuildTask, exc: Exception) -> None:
        if connection.is_transient_error(exc):
            self._dashboard.rollback()   # leave state clean for the retry loop
            raise

        if self._claimed_run is None or self._claimed_run.run_id != task.run_id:
            raise BuilderError("Build task was not claimed on this session.")

        error_name = type(exc).__name__[:255]  # log class name only, never raw error text
        logger.warning("Builder failed run %s (%s).", task.run_id, error_name)
        if self._run_map.get(task.run_id) == "running":
            write.fail_run(self._dashboard, task.run_id, error_name)
            self._run_map[task.run_id] = "failed"

        write.execute(
            self._dashboard,
            "UPDATE builder_checkpoints SET build_status='failed',last_error=%s,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s",
            (error_name, task.run_id),
        )
        self._checkpoint_map[task.run_id]["build_status"] = "failed"
        self._checkpoint_map[task.run_id]["last_error"] = error_name
        self._dashboard.commit()


# Function to open a locked DB2 build session paired with one consistent DB1 snapshot, because build steps share one lock
@contextmanager
def open_build_session(*, connect: Callable[[str], Any] | None = None) -> Generator[BuildSession, None, None]:
    connector = connection.connect if connect is None else connect
    dashboard: Any = connector("dashboard_writer")
    try:
        with write.worker_lock(dashboard):  # serialize builder sessions across worker processes
            # This part pulls DB2 state and one consistent DB1 snapshot before selecting or restoring work
            checkpoint_map, run_map = _read_build_state(dashboard)
            source_started = time.perf_counter()
            snapshot = _source_snapshot(checkpoint_map, connect=connector, no_runs=not run_map)
            source_read_ms = (time.perf_counter() - source_started) * 1000

            yield BuildSession(dashboard, connector, checkpoint_map, run_map, snapshot, source_read_ms)
    finally:
        dashboard.close()
