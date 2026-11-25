from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
import signal
import sys
import time
from typing import Any

from checker import reports, rows
import config
from etl_trace import Trace, span
from ingest import file_loader
from store import build as build_store

# --- CONSTANTS & COMPATIBILITY ALIASES ---

POLL_SECONDS = 5.0
SourceRun = build_store.SourceRun
_choose_candidate = build_store._choose_candidate  # pyright: ignore[reportPrivateUsage] -- compatibility alias for test_split_db_schema


# --- ORCHESTRATION & ENTRYPOINT ---

# Function to validate source frame, run checks and reports, and publish DB2 results via session
def _build(session: build_store.BuildSession, task: build_store.BuildTask, frame: Any) -> None:
    month = task.period_month
    origin = f"API HUBNET {month:%Y-%m}" if task.source == "hubnet" else f"Berkas sumber {task.source}"
    frame = file_loader.check_ready(frame, origin=origin)
    session.validate_month(frame, month)

    # Function to persist builder check percentages onto the mirrored runs row
    def report_progress(phase: str, pct: int) -> None:
        session.report_progress(task.run_id, phase, pct)

    checked = rows.build(frame, report_progress)
    report = reports.build(checked, report_progress)
    session.publish_build(task, checked, report)


# Function to run one builder cycle of recovery, claiming, checking, and publication, because split DB builds publish asynchronously
def run_once(*, connect: Callable[[str], Any] | None = None) -> str | None:
    with build_store.open_build_session(connect=connect) as session:
        if session.restore_history_if_needed():
            return None

        task = session.claim_next_build()
        if task is None:
            return None
        if task.already_published:
            return task.run_id

        # Check and publish under Trace spans; roll back transient DB faults, fail permanent ones.
        try:
            with Trace(config.RESULTS_DIR / "etl-traces", task.period_month.strftime("%Y-%m"), process="builder") as trace:
                trace.run_id = task.run_id
                with span("builder.build_and_publish", source_read_ms=task.source_read_ms, source_rows=len(task.records)):
                    frame = file_loader.normalize(list(task.records))
                    task.clear_records()      # free raw JSON objects before checking/report memory peaks
                    _build(session, task, frame)
            return task.run_id
        except Exception as exc:  # Per-run isolation: fail only this candidate without leaking raw error text
            session.fail_build(task, exc)
            return None


# Function to validate --poll-seconds CLI values, because invalid intervals would busy-spin or crash sleep()
def parse_poll_seconds(value: str) -> float:
    try:
        seconds = float(value)
        if 0 < seconds < float("inf"):
            return seconds
    except (TypeError, ValueError):
        pass
    raise argparse.ArgumentTypeError("poll-seconds must be a finite value greater than zero.")


# Function to run the polling builder daemon until SIGINT or SIGTERM, because split mode builds continuously
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build dashboard results from the source registry.")
    parser.add_argument("--poll-seconds", type=parse_poll_seconds, default=POLL_SECONDS)
    args = parser.parse_args(argv)
    stopped = False

    # Function to set the shutdown flag on POSIX/Windows stop signals
    def stop(_signum: int, _frame: Any) -> None:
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
        except build_store.RETRYABLE_ERRORS as exc:  # Retry transient DB/lock/OS errors; crash on bugs
            print(f"Builder retry ({type(exc).__name__}).", file=sys.stderr, flush=True)
        if not stopped:
            time.sleep(args.poll_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
