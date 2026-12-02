import argparse
from collections.abc import Callable, Sequence
from datetime import date
import json
import sys
from typing import Any
from uuid import UUID, uuid4

import config
from ingest import hubnet_client
from store import control, errors


# --- SOURCE INGEST ---

# Function to validate loader and store raw records into DB1, because builder.py handles checking and publishing
def run(
    month: date,
    load_records: Callable[[], list[dict[str, Any]]],
    source: str = "file",
    connect: Callable[[str], Any] | None = None,
    run_id: str | None = None,
) -> errors.RunOutcome:
    if not callable(load_records):
        raise TypeError("load_records must be callable.")

    requested_id = config.parse_run_id(run_id) if run_id is not None else str(uuid4())

    def announce_started(_reg: dict[str, Any] | None) -> None:
        print(f"Started run: {requested_id}", file=sys.stderr, flush=True)

    ingested = control.ingest_source_run(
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


# --- CLI HELPERS ---

# Function to parse --month into a month-start date, because argparse needs ArgumentTypeError for clean CLI messages
def parse_month(value: str) -> date:
    try:
        return config.parse_month(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Gunakan bulan YYYY-MM, misalnya 2026-08.") from exc


# Function to validate --run-id as a canonical UUID, because bad IDs should fail before touching the DB
def parse_run_id(value: str) -> str:
    try:
        return config.parse_run_id(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("run_id harus berupa UUID.") from exc


# Function to load raw flight dicts from a JSON file, because --file feeds the same pipeline as Hubnet
def load_file_records(path: str) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as source_file:
        data: list[dict[str, Any]] = json.load(source_file)
        return data


# Function to map an already-known DB1 run_id to an exit code, because CLI retries should be idempotent
def _handle_existing(outcome: errors.RunOutcome) -> int:
    run_id = str(UUID(outcome.run_id))
    if outcome.status is errors.RunStatus.COMPLETED:
        print(f"Ingested run: {run_id} status=ingested")
        return 0
    print(f"Existing run: {run_id} status={outcome.status.value}")
    return 1


# --- ENTRYPOINT ---

# Function to run the worker CLI and translate errors to exit codes, because scripts and triggers run it as a subprocess
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ambil satu bulan sumber dan simpan ke DB1.")
    parser.add_argument("--month", required=True, type=parse_month)
    parser.add_argument("--run-id", type=parse_run_id)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="Ekspor lokal satu bulan yang sudah tersedia.")
    source.add_argument("--hubnet", action="store_true", help="Ambil satu bulan dari HUBNET_BASE_URL lewat HTTP.")
    args = parser.parse_args(argv)
    source_name = "hubnet" if args.hubnet else "file"

    try:
        if args.hubnet:
            def load_records() -> list[dict[str, Any]]:
                return hubnet_client.fetch_month(args.month.strftime("%Y-%m"))
        else:
            file_path = str(args.file)

            def load_records() -> list[dict[str, Any]]:
                return load_file_records(file_path)

        result = run(args.month, load_records, source=source_name, run_id=args.run_id)
        print(f"Ingested run: {UUID(result.run_id)} status={result.status.value}")
        return 0
    except errors.RunAlreadyExists as exc:
        return _handle_existing(exc.outcome)
    except errors.RunIdConflict:
        print("Worker gagal (RunIdConflict); run_id sudah dipakai untuk bulan atau sumber lain.", file=sys.stderr)
        return 1
    except errors.WorkerBusy:
        print("Worker lain masih berjalan.", file=sys.stderr)
        return 2
    except Exception as exc:  # report class name only so secrets never leak to stderr
        print(f"Worker gagal ({type(exc).__name__}); hasil publik lama dipertahankan bila publikasi belum selesai.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
