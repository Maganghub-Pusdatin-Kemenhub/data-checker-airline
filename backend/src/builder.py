"""Build dashboard results from committed source-registry runs.

The source database is read-only here. The dashboard database is the only
database written by this process. A short source snapshot is materialized
before normalization and checking start.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID

import config
from db import connection, write
from db import source as source_store
from etl_trace import TimedConnection, Trace, span
from ingest import file_loader
from pipeline import reports, rows

POLL_SECONDS = 5.0
SOURCE_STATUSES = {"running", "completed", "failed", "metadata_only"}
TERMINAL_BUILD_STATUSES = {"published", "failed", "superseded"}
ACTIVE_BUILD_STATUSES = {"pending", "processing"}


class BuilderError(RuntimeError):
    """Raised when a committed source run cannot be built safely."""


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


def _canonical_run_id(value: Any) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise BuilderError("Source registry contains an invalid run_id.") from exc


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
        run_id=_canonical_run_id(row["run_id"]),
        period_month=period_month,
        source=str(row["source"]),
        status=status,
        started_at=row["started_at"],
        finished_at=finished_at,
        record_count=int(row["record_count"]),
        ingest_sequence=int(row["ingest_sequence"]),
        error_message=row.get("error_message"),
        payload_deleted_at=row["payload_deleted_at"],
        delivered_at=row["delivered_at"],
        legacy_metadata=source_store.decode_legacy_metadata(row["legacy_metadata"]),
        delivery_metadata=source_store.decode_run_metadata(row["delivery_metadata"]),
    )


def _completion_key(run: SourceRun) -> tuple[int, str]:
    if run.finished_at is None:
        raise BuilderError("Completed source run has no finished_at.")
    if run.ingest_sequence <= 0:
        raise BuilderError("Source registry has no valid ingest sequence.")
    return run.ingest_sequence, run.run_id


def _read_build_state(conn) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    checkpoints = write.execute(conn, """SELECT run_id,period_month,source,source_status,
        source_started_at,source_finished_at,source_record_count,build_status,attempts,last_error
        ,source_sequence,migration_snapshot_id FROM builder_checkpoints""")
    checkpoint_map = {
        row[0]: {
            "run_id": row[0], "period_month": row[1], "source": row[2],
            "source_status": row[3], "source_started_at": row[4],
            "source_finished_at": row[5], "source_record_count": int(row[6]),
            "build_status": row[7], "attempts": int(row[8]), "last_error": row[9],
            "source_sequence": int(row[10]),
            "migration_snapshot_id": row[11],
        }
        for row in checkpoints
    }
    runs = write.execute(conn, """SELECT run_id,status,period_month,started_at,finished_at,
        published_at FROM runs""")
    run_map = {
        row[0]: {"status": row[1], "period_month": row[2], "started_at": row[3],
                 "finished_at": row[4], "published_at": row[5]}
        for row in runs
    }
    return checkpoint_map, run_map


def _choose_candidate(registry: tuple[SourceRun, ...], checkpoint_map: dict[str, dict[str, Any]]) -> SourceRun | None:
    """Choose the newest pending completed run per month, then the newest overall.

    A permanently failed newer build does not block an older unprocessed source
    run. Published, failed, and superseded runs are terminal and are not retried.
    """
    by_month: dict[date, list[SourceRun]] = defaultdict(list)
    for source_run in registry:
        if source_run.status == "completed" and source_run.payload_deleted_at is None:
            by_month[source_run.period_month].append(source_run)
    candidates: list[SourceRun] = []
    for month_runs in by_month.values():
        for source_run in sorted(month_runs, key=_completion_key, reverse=True):
            checkpoint = checkpoint_map.get(source_run.run_id)
            state = checkpoint["build_status"] if checkpoint else _initial_build_status(source_run)
            if state in ACTIVE_BUILD_STATUSES:
                candidates.append(source_run)
                break
    return max(candidates, key=_completion_key) if candidates else None


def _decode_record(value: Any) -> dict[str, Any]:
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise BuilderError("Source record payload must be a JSON object.")
    return value


def _needs_history_restore(registry, checkpoints, no_runs):
    for item in registry:
        if item.legacy_metadata is not None:
            saved = checkpoints.get(item.run_id)
            if saved is None or saved["migration_snapshot_id"] != item.legacy_metadata["migration_id"]:
                return True
    return no_runs and any(item.delivery_metadata is not None for item in registry)


def _source_snapshot(checkpoints: dict[str, dict[str, Any]], *, connect=connection.connect,
                     no_runs=False) -> SourceSnapshot:
    """Read registry metadata and at most one month's rows in one short snapshot."""
    conn = connect("source_read")
    try:
        conn.start_transaction(consistent_snapshot=True, isolation_level="REPEATABLE READ", readonly=True)
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute("""SELECT run_id,period_month,source,status,started_at,finished_at,record_count,error_message,ingest_sequence,
                payload_deleted_at,delivered_at,legacy_metadata,delivery_metadata
                FROM source_runs ORDER BY period_month,ingest_sequence DESC""")
            registry = tuple(_as_source_run(row) for row in cur.fetchall())
            if _needs_history_restore(registry, checkpoints, no_runs):
                return SourceSnapshot(registry, None, ())
            candidate = _choose_candidate(registry, checkpoints)
            records: tuple[dict[str, Any], ...] = ()
            if candidate is not None:
                by_id = {item.run_id: item for item in registry}
                def reference(item):
                    if item is None:
                        return None
                    return {"run_id": item.run_id, "month": item.period_month.strftime("%Y-%m"),
                            "status": item.status, "record_count": item.record_count,
                            "payload_deleted_at": item.payload_deleted_at, "legacy_metadata": item.legacy_metadata}
                owner_id = source_store.payload_owner(reference(candidate), lambda key: reference(by_id.get(key)))
                cur.execute("""SELECT row_no,payload FROM source_records
                    WHERE run_id=%s ORDER BY row_no""", (owner_id,))
                source_rows = cur.fetchall()
                if (len(source_rows) != candidate.record_count
                        or any(row["row_no"] != index for index, row in enumerate(source_rows, 1))):
                    raise BuilderError("Source record count does not match the completed registry row.")
                records = tuple(_decode_record(row["payload"]) for row in source_rows)
        finally:
            cur.close()
        # End the read-only transaction before any normalization or checker CPU.
        conn.commit()
        return SourceSnapshot(registry, candidate, records)
    finally:
        conn.close()


def _initial_build_status(source_run: SourceRun) -> str:
    if source_run.delivery_metadata is not None and source_run.delivery_metadata["status"] == "failed":
        return "failed"
    if source_run.status == "metadata_only" or source_run.payload_deleted_at is not None:
        if source_run.legacy_metadata and source_run.legacy_metadata["run"].get("status") == "failed":
            return "failed"
        return "superseded"
    return {"running": "waiting", "completed": "pending", "failed": "failed"}[source_run.status]


def _next_build_status(source_run: SourceRun, prior: dict[str, Any] | None) -> str:
    if prior is None:
        return _initial_build_status(source_run)
    state = prior["build_status"]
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


def _mirror_source_run(conn, source_run: SourceRun, build_status: str, run_map: dict[str, dict[str, Any]]) -> None:
    run_id = source_run.run_id
    current = run_map.get(run_id)
    if current is None:
        target_status = "failed" if source_run.status == "failed" else "running"
        phase = "Sumber gagal" if target_status == "failed" else (
            "Menunggu sumber" if source_run.status == "running" else "Menunggu pemeriksaan"
        )
        finished_at = source_run.finished_at if target_status == "failed" else None
        error = "Sumber tidak menyelesaikan pengambilan bulan." if target_status == "failed" else None
        write.execute(conn, """INSERT INTO runs
            (run_id,period_month,source,status,started_at,finished_at,published_at,phase,
             progress_pct,error_message,schema_version,record_count)
            VALUES (%s,%s,%s,%s,%s,%s,NULL,%s,0,%s,%s,%s)""",
            (run_id, source_run.period_month, source_run.source, target_status,
             source_run.started_at, finished_at, phase, error,
             config.SCHEMA_VERSI, source_run.record_count))
        run_map[run_id] = {"status": target_status, "period_month": source_run.period_month,
                           "started_at": source_run.started_at, "finished_at": finished_at,
                           "published_at": None}
        return

    # A result already published or superseded is immutable metadata. Source
    # lifecycle updates must never turn it back into a pending run.
    if current["status"] in {"published", "superseded"}:
        return
    if current["status"] == "failed":
        return
    if source_run.status == "failed":
        error = "Sumber tidak menyelesaikan pengambilan bulan."
        write.execute(conn, """UPDATE runs SET status='failed',finished_at=%s,
            phase='Sumber gagal',error_message=%s WHERE run_id=%s AND status='running'""",
            (source_run.finished_at, error, run_id))
        current.update(status="failed", finished_at=source_run.finished_at)
        return
    phase = "Menunggu pemeriksaan" if source_run.status == "completed" else "Menunggu sumber"
    write.execute(conn, """UPDATE runs SET phase=%s,record_count=%s
        WHERE run_id=%s AND status='running'""", (phase, source_run.record_count, run_id))


def _sync_registry(conn, registry: tuple[SourceRun, ...], checkpoint_map: dict[str, dict[str, Any]],
                   run_map: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    for source_run in registry:
        prior = checkpoint_map.get(source_run.run_id)
        if prior is not None and prior["source_sequence"] != source_run.ingest_sequence:
            raise BuilderError("Source run identity was reused with a different ingest sequence.")
        state = _next_build_status(source_run, prior)
        values = {
            "period_month": source_run.period_month,
            "source": source_run.source,
            "source_status": source_run.status,
            "source_started_at": source_run.started_at,
            "source_finished_at": source_run.finished_at,
            "source_record_count": source_run.record_count,
            "build_status": state,
            "last_error": source_run.error_message if source_run.error_message is not None
                          else prior["last_error"] if prior else None,
        }
        params = tuple(values.values())
        if prior is None:
            write.execute(conn, """INSERT INTO builder_checkpoints
                (run_id,period_month,source,source_status,source_started_at,source_finished_at,
                 source_record_count,build_status,attempts,last_error,source_sequence)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s)""",
                (source_run.run_id, *params, source_run.ingest_sequence))
        else:
            write.execute(conn, """UPDATE builder_checkpoints SET period_month=%s,source=%s,
                source_status=%s,source_started_at=%s,source_finished_at=%s,
                source_record_count=%s,build_status=%s,last_error=%s,updated_at=UTC_TIMESTAMP(6)
                WHERE run_id=%s""",
                (*params, source_run.run_id))
        checkpoint_map[source_run.run_id] = {
            **values,
            "run_id": source_run.run_id,
            "attempts": int(prior["attempts"]) if prior else 0,
            "source_sequence": source_run.ingest_sequence,
            "migration_snapshot_id": prior["migration_snapshot_id"] if prior else None,
        }
    return checkpoint_map


def _mark_unpublished_older(conn, source_run: SourceRun, checkpoint_map: dict[str, dict[str, Any]],
                            run_map: dict[str, dict[str, Any]]) -> None:
    """Retain but terminally mark older unprocessed completed metadata."""
    target_key = _completion_key(source_run)
    reason = "Run sumber yang lebih lama dilewati sebelum publikasi hasil terbaru."
    for run_id, checkpoint in checkpoint_map.items():
        if checkpoint["period_month"] != source_run.period_month:
            continue
        if checkpoint["source_status"] != "completed" or checkpoint["build_status"] not in ACTIVE_BUILD_STATUSES:
            continue
        finished_at = checkpoint["source_finished_at"]
        if finished_at is None or (checkpoint["source_sequence"], run_id) >= target_key:
            continue
        write.execute(conn, """UPDATE builder_checkpoints SET build_status='superseded',
            last_error=%s,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s""", (reason, run_id))
        checkpoint["build_status"] = "superseded"
        checkpoint["last_error"] = reason
        _retire_interrupted_build(conn, run_id, run_map)


def _retire_interrupted_build(conn, run_id, run_map):
    # A row in runs exists only if a build was actually attempted. Source-only
    # inputs remain completed in source_runs and superseded in the checkpoint.
    existing = run_map.get(run_id)
    if existing and existing["status"] == "running":
        write.execute(conn, """UPDATE runs SET status='failed',finished_at=UTC_TIMESTAMP(6),
            phase='Pengolahan terputus; sumber baru dipilih',error_message='InterruptedBuild'
            WHERE run_id=%s AND status='running'""", (run_id,))
        existing["status"] = "failed"


def _mark_stale_before_build(conn, checkpoint_map: dict[str, dict[str, Any]],
                             run_map: dict[str, dict[str, Any]]) -> None:
    published_by_month: dict[date, tuple[int, str]] = {}
    for run_id, checkpoint in checkpoint_map.items():
        if checkpoint["build_status"] != "published" or checkpoint["source_finished_at"] is None:
            continue
        key = (checkpoint["source_sequence"], run_id)
        month = checkpoint["period_month"]
        if month not in published_by_month or key > published_by_month[month]:
            published_by_month[month] = key
    reason = "Run sumber selesai sebelum hasil yang sudah terbit."
    for run_id, checkpoint in checkpoint_map.items():
        if checkpoint["build_status"] not in ACTIVE_BUILD_STATUSES:
            continue
        if checkpoint["source_status"] != "completed" or checkpoint["source_finished_at"] is None:
            continue
        current = published_by_month.get(checkpoint["period_month"])
        if current is None or (checkpoint["source_sequence"], run_id) > current:
            continue
        write.execute(conn, """UPDATE builder_checkpoints SET build_status='superseded',
            last_error=%s,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s""", (reason, run_id))
        checkpoint["build_status"] = "superseded"
        checkpoint["last_error"] = reason
        _retire_interrupted_build(conn, run_id, run_map)


def _mark_processing(conn, source_run: SourceRun, checkpoint_map: dict[str, dict[str, Any]]) -> None:
    prior = checkpoint_map[source_run.run_id]
    write.execute(conn, """UPDATE builder_checkpoints SET build_status='processing',
        attempts=attempts+1,last_error=NULL,updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s""",
        (source_run.run_id,))
    write.execute(conn, """UPDATE runs SET phase='Memeriksa hasil sumber',progress_pct=5
        WHERE run_id=%s AND status='running'""", (source_run.run_id,))
    prior["build_status"] = "processing"
    prior["attempts"] = int(prior["attempts"]) + 1
    prior["last_error"] = None


def _mark_published(conn, source_run: SourceRun, checkpoint_map: dict[str, dict[str, Any]],
                    run_map: dict[str, dict[str, Any]]) -> None:
    write.execute(conn, """UPDATE builder_checkpoints SET build_status='published',last_error=NULL,
        updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s""", (source_run.run_id,))
    checkpoint_map[source_run.run_id]["build_status"] = "published"
    checkpoint_map[source_run.run_id]["last_error"] = None
    if source_run.run_id in run_map:
        run_map[source_run.run_id]["status"] = "published"
    _mark_unpublished_older(conn, source_run, checkpoint_map, run_map)


def _mark_failed(conn, source_run: SourceRun, checkpoint_map: dict[str, dict[str, Any]],
                 run_map: dict[str, dict[str, Any]], error: Exception) -> None:
    error_name = type(error).__name__[:255]
    current = run_map.get(source_run.run_id)
    if current and current["status"] == "running":
        write.fail_run(conn, source_run.run_id, error_name)
    write.execute(conn, """UPDATE builder_checkpoints SET build_status='failed',last_error=%s,
        updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s""", (error_name, source_run.run_id))
    checkpoint_map[source_run.run_id]["build_status"] = "failed"
    checkpoint_map[source_run.run_id]["last_error"] = error_name
    if source_run.run_id in run_map and run_map[source_run.run_id]["status"] == "running":
        run_map[source_run.run_id].update(status="failed", finished_at=datetime.now(timezone.utc).replace(tzinfo=None))


def _is_transient_database_error(error: BaseException) -> bool:
    return connection.is_transient_error(error)


def _build(conn, source_run: SourceRun, frame) -> None:
    month = source_run.period_month
    origin = f"API HUBNET {month:%Y-%m}" if source_run.source == "hubnet" else f"Berkas sumber {source_run.source}"
    frame = file_loader.periksa_siap_diperiksa(frame, asal=origin)
    write.validate_month(frame, month)
    def progress(phase, percent):
        write.progress(conn, source_run.run_id, phase, percent)
    checked = rows.build(frame, progress)
    report = reports.build(checked, progress)
    # The complete source is owned by DB1. Do not serialize a second source
    # document or populate redundant detail tables on DB2.
    write.publish(conn, source_run.run_id, checked, report, include_source=False,
                  include_detail_tables=False, restore_published_at=source_run.delivered_at)


def run_once(*, connect=connection.connect) -> str | None:
    """Mirror source metadata and publish at most one eligible completed run."""
    dashboard = connect("dashboard_writer")
    try:
        with write.worker_lock(dashboard):
            checkpoint_map, run_map = _read_build_state(dashboard)
            source_started = time.perf_counter()
            snapshot = _source_snapshot(checkpoint_map, connect=connect, no_runs=not run_map)
            source_read_ms = (time.perf_counter() - source_started) * 1000
            if _needs_history_restore(snapshot.registry, checkpoint_map, not run_map):
                from db.cqrs_migration import restore_history
                restore_history(dashboard, connect=connect)
                return None
            _sync_registry(dashboard, snapshot.registry, checkpoint_map, run_map)
            _mark_stale_before_build(dashboard, checkpoint_map, run_map)
            candidate = snapshot.candidate
            if candidate is None:
                dashboard.commit()
                return None

            # Reconcile a lost commit acknowledgement before rebuilding anything.
            target = run_map.get(candidate.run_id)
            checkpoint = checkpoint_map[candidate.run_id]
            if target and target["status"] in {"published", "superseded"}:
                checkpoint["build_status"] = "published" if target["status"] == "published" else "superseded"
                write.execute(dashboard, """UPDATE builder_checkpoints SET build_status=%s,
                    updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s""",
                    (checkpoint["build_status"], candidate.run_id))
                dashboard.commit()
                return candidate.run_id if target["status"] == "published" else None
            if target and target["status"] == "failed":
                checkpoint["build_status"] = "failed"
                write.execute(dashboard, """UPDATE builder_checkpoints SET build_status='failed',
                    updated_at=UTC_TIMESTAMP(6) WHERE run_id=%s""", (candidate.run_id,))
                dashboard.commit()
                return None
            if checkpoint["build_status"] not in ACTIVE_BUILD_STATUSES:
                dashboard.commit()
                return None
            _mirror_source_run(dashboard, candidate, checkpoint["build_status"], run_map)
            _mark_processing(dashboard, candidate, checkpoint_map)
            dashboard.commit()
            try:
                with Trace(config.RESULTS_DIR / "etl-traces", candidate.period_month.strftime("%Y-%m"),
                           process="builder") as trace:
                    trace.run_id = candidate.run_id
                    with span("builder.build_and_publish", source_read_ms=source_read_ms,
                              source_rows=len(snapshot.records)):
                        frame = file_loader.normalize(list(snapshot.records))
                        # Match the original worker's lifetime: raw input must
                        # not stay resident throughout checking/report creation.
                        del snapshot
                        timed = TimedConnection(dashboard)
                        _build(timed, candidate, frame)
                        _mark_published(timed, candidate, checkpoint_map, run_map)
                        timed.commit()
                return candidate.run_id
            except Exception as exc:
                if _is_transient_database_error(exc):
                    dashboard.rollback()
                    raise
                _mark_failed(dashboard, candidate, checkpoint_map, run_map, exc)
                dashboard.commit()
                return None
    finally:
        dashboard.close()


def parse_poll_seconds(value: str) -> float:
    try:
        seconds = float(value)
        if seconds > 0 and seconds < float("inf"):
            return seconds
    except (TypeError, ValueError):
        pass
    raise argparse.ArgumentTypeError("poll-seconds must be a finite value greater than zero.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build dashboard results from the source registry.")
    parser.add_argument("--poll-seconds", type=parse_poll_seconds, default=POLL_SECONDS)
    args = parser.parse_args(argv)
    stopped = False

    def stop(_signum, _frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop)
    while not stopped:
        try:
            published = run_once()
            if published:
                print(f"Published run: {published}", flush=True)
        except Exception as exc:  # noqa: BLE001 - keep the background service alive
            # Driver messages can contain host and account details. Keep logs safe.
            print(f"Builder retry ({type(exc).__name__}).", file=sys.stderr, flush=True)
        if not stopped:
            time.sleep(args.poll_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
