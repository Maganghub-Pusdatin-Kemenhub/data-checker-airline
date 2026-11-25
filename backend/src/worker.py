import argparse
from collections.abc import Callable, Sequence
from datetime import date
import json
import sys
from typing import Any
from uuid import UUID, uuid4

import pandas as pd

from checker import reports, rows
import config
from etl_trace import Trace, current, span
from ingest import file_loader, hubnet_client
from store import control, errors, run as run_store


# --- INGEST & RUN EXECUTION ---

# Function to run split-DB intake into source_runs/source_records, because split mode defers checking to builder
def _run_split(
    month: date,
    load_records: Callable[[], list[dict[str, Any]]],
    source: str,
    connect: Callable[[str], Any] | None,
    run_id: str | None,
) -> errors.RunOutcome:
    requested_id = config.parse_run_id(run_id) if run_id is not None else str(uuid4())
    active_trace = current()
    if active_trace is not None:
        active_trace.run_id = requested_id

    # Function to print the run_id banner once source_runs records intake, because CLI callers log started IDs
    def announce_started(_reg: dict[str, Any] | None) -> None:
        print(f"Started run: {requested_id}", file=sys.stderr, flush=True)

    with span("source.ingest"):
        ingested = run_store.ingest_source_run(
            load_records, month, source, requested_id, connect=connect,
            on_started=announce_started,
        )
    return errors.RunOutcome(
        run_id=str(UUID(str(ingested["run_id"]))),
        status=errors.RunStatus.INGESTED,
        month=ingested.get("month"),
        source=ingested.get("source"),
        record_count=ingested.get("record_count"),
    )


# Function to execute one ETL run in either split-ingest or single-DB mode, because topology depends on DB env vars
def run(
    month: date,
    load_frame: Callable[[], pd.DataFrame] | None = None,
    source: str = "file",
    connect: Callable[..., Any] | None = None,
    run_id: str | None = None,
    *,
    load_records: Callable[[], list[dict[str, Any]]] | None = None,
    normalize_records: Callable[[list[dict[str, Any]]], pd.DataFrame] | None = None,
) -> errors.RunOutcome:
    if load_records is not None and not callable(load_records):
        raise TypeError("load_records must be callable.")
    if load_records is None and not callable(load_frame):
        raise TypeError("A frame loader or raw-record loader is required.")
    if load_records is not None and not control.is_split_mode() and not callable(normalize_records):
        raise TypeError("normalize_records must be callable with load_records.")
    if control.is_split_mode():
        if load_records is None:
            raise TypeError("Split ingestion requires raw records; the builder owns normalization and checks.")
        return _run_split(month, load_records, source, connect, run_id)

    # Acquire exclusive DB session lock, create running row, check records, and commit or mark failed.
    with run_store.open_run_session(connect=connect) as session:
        active_id = session.begin_run(month, source, run_id)
        try:
            print(f"Started run: {active_id}", file=sys.stderr, flush=True)

            # Function to persist ETL progress checkpoints during long runs, because status UI polls MySQL
            def notify(phase: str, pct: int) -> None:
                session.report_progress(active_id, phase, pct)

            notify("Memuat sumber", 5)
            if load_records is not None:
                assert normalize_records is not None
                records = load_records()
                frame = normalize_records(records)
                del records                  # release raw dicts before checking/reporting memory peak
            else:
                assert load_frame is not None
                frame = load_frame()
            session.validate_month(frame, month)
            checked = rows.build(frame, notify)
            report = reports.build(checked, notify)
            notify("Menyimpan hasil", 90)
            session.publish_run(active_id, checked, report)
            return errors.RunOutcome(
                run_id=active_id,
                status=errors.RunStatus.PUBLISHED,
                month=month.strftime("%Y-%m"),
                source=source,
            )
        except BaseException as exc:
            # Persist only the exception class so driver/source secrets stay out of DB.
            session.fail_run(active_id, type(exc).__name__)
            raise


# --- CLI HELPERS ---

# Function to parse --month CLI arguments into a month-start date, because invalid syntax must raise argparse errors
def parse_month(value: str) -> date:
    try:
        return config.parse_month(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Gunakan bulan YYYY-MM, misalnya 2026-08.") from exc


# Function to parse --run-id CLI arguments into canonical UUIDs, because invalid IDs fail argument parsing early
def parse_run_id(value: str) -> str:
    try:
        return config.parse_run_id(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("run_id harus berupa UUID.") from exc


# Function to normalize raw source dicts and verify schema readiness, because single-DB mode checks locally
def _normalize_month_records(records: object, month: date, source: str) -> pd.DataFrame:
    frame = file_loader.normalize(records)
    origin = f"API HUBNET {month:%Y-%m}" if source == "hubnet" else f"Berkas sumber {source}"
    return file_loader.check_ready(frame, origin=origin)


# Function to load raw JSON flight records from a local export path, because --file reads UTF-8 JSON lists
def load_file_records(path: str) -> list[dict[str, Any]]:
    with span("ingest.file_loader.load_raw"):
        with span("ingest.file_loader.load.with_open"), open(path, encoding="utf-8") as source_file:
            data: list[dict[str, Any]] = json.load(source_file)
            return data


# Function to translate an existing typed run outcome into an idempotent CLI exit code, because retries re-use run_id
def _handle_existing(outcome: errors.RunOutcome) -> int:
    run_id = str(UUID(outcome.run_id))
    if outcome.status is errors.RunStatus.COMPLETED:
        print(f"Ingested run: {run_id} status=ingested")
        return 0
    print(f"Existing run: {run_id} status={outcome.status.value}")
    return 0 if outcome.status in (errors.RunStatus.PUBLISHED, errors.RunStatus.SUPERSEDED) else 1


# --- ENTRYPOINT ---

# Function to parse CLI flags, select hubnet/file loader, and map domain errors to exit codes, because worker runs as subprocess
def _main(argv: Sequence[str] | None = None) -> int:
    # Parse CLI arguments and seed the active Trace metadata.
    parser = argparse.ArgumentParser(description="Ambil dan periksa satu bulan, lalu publikasikan ke MySQL.")
    parser.add_argument("--month", required=True, type=parse_month)
    parser.add_argument("--run-id", type=parse_run_id)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="Ekspor lokal satu bulan yang sudah tersedia.")
    source.add_argument("--hubnet", action="store_true", help="Ambil satu bulan dari HUBNET_BASE_URL lewat HTTP.")
    with span("prepare.arguments"):
        args = parser.parse_args(argv)
        active_trace = current()
        if active_trace is not None:
            active_trace.month = args.month.strftime("%Y-%m")
    with span("prepare.configuration"):
        source_name = "hubnet" if args.hubnet else "file"

    # Build deferred source callbacks and execute either split ingest or direct publish.
    try:
        if args.hubnet:
            # Function to fetch month JSON records from HUBNET on demand, because locks are held only during run()
            def load_records() -> list[dict[str, Any]]:
                return hubnet_client.fetch_month(args.month.strftime("%Y-%m"))

            # Function to normalize fetched HUBNET records inside worker.run, because errors record against active_id
            def normalize_records(records: object) -> pd.DataFrame:
                return _normalize_month_records(records, args.month, "hubnet")
        else:
            file_path = str(args.file)

            # Function to read local JSON records on demand, because reading waits until lock acquisition
            def load_records() -> list[dict[str, Any]]:
                return load_file_records(file_path)

            # Function to normalize file JSON records inside worker.run, because errors record against active_id
            def normalize_records(records: object) -> pd.DataFrame:
                return _normalize_month_records(records, args.month, file_path)
        result = run(args.month, None, source=source_name, run_id=args.run_id,
                     load_records=load_records, normalize_records=normalize_records)
        if result.status is errors.RunStatus.INGESTED:
            print(f"Ingested run: {UUID(result.run_id)} status=ingested")
        else:
            print(f"Published run: {UUID(result.run_id)}")
        return 0
    except errors.RunAlreadyExists as exc:
        return _handle_existing(exc.outcome)
    except errors.RunIdConflict:
        print("Worker gagal (RunIdConflict); run_id sudah dipakai untuk bulan atau sumber lain.", file=sys.stderr)
        return 1
    except errors.WorkerBusy:
        print("Worker lain masih berjalan.", file=sys.stderr)
        return 2
    except Exception as exc:  # CLI boundary: report class name only so secrets never leak to stderr
        print(f"Worker gagal ({type(exc).__name__}); hasil publik lama dipertahankan bila publikasi belum selesai.", file=sys.stderr)
        return 1


# Function to wrap _main in a Trace file and record its exit code, because every worker invocation writes diagnostics
def main(argv: Sequence[str] | None = None) -> int:
    with Trace(config.RESULTS_DIR / "etl-traces", "unselected") as trace:
        with span("etl.attempt") as info:
            code = _main(argv)
            trace.exit_code = code
            info["returncode"] = code
            return code


if __name__ == "__main__":
    raise SystemExit(main())
