"""One-shot worker. HTTP adapters and source normalization remain separate."""

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import config
from db import connection, write
from etl_trace import TimedConnection, Trace, action, current, span
from ingest import file_loader, hubnet_client
from pipeline import reports, rows


def run(month, load_frame=None, source="file", connect=connection.connect, run_id=None,
        *, load_records=None, normalize_records=None):
    """Inject a normalized-frame loader; never invoke check_service's JSON writes."""
    if load_records is not None and not callable(load_records):
        raise TypeError("load_records must be callable.")
    if load_records is None and not callable(load_frame):
        raise TypeError("A frame loader or raw-record loader is required.")
    if (load_records is not None and not connection.split_enabled()
            and not callable(normalize_records)):
        raise TypeError("normalize_records must be callable with load_records.")
    if connection.split_enabled():
        if load_records is None:
            raise TypeError("Split ingestion requires raw records; the builder owns normalization and checks.")
        from db import source as source_store

        requested_run_id = str(UUID(run_id)) if run_id is not None else str(uuid4())
        if current():
            current().run_id = requested_run_id
        with span("source.ingest"):
            return source_store.ingest_from_loader(
                load_records, month, source, requested_run_id, connect=connect,
                on_started=lambda _registry: print(
                    f"Started run: {requested_run_id}", file=sys.stderr, flush=True,
                ),
            )

    with span("mysql.connect"):
        conn = connect()
        if current():
            conn = TimedConnection(conn)
    requested_run_id = run_id
    run_id = None
    try:
        with write.worker_lock(conn):
            if requested_run_id is not None:
                existing = write.get_run(conn, requested_run_id)
                if existing is not None:
                    if existing["month"] != month.strftime("%Y-%m"):
                        raise write.RunIdConflict("run_id sudah dipakai untuk bulan lain.")
                    if existing["status"] == "running":
                        # We hold the database-wide worker lock, so this running
                        # row has no live worker and is safe to recover.
                        write.recover_interrupted(conn)
                        existing = write.get_run(conn, requested_run_id)
                    if current():
                        current().run_id = requested_run_id
                    raise write.RunAlreadyExists(existing)
            write.recover_interrupted(conn)
            if requested_run_id is None:
                run_id = write.start_run(conn, month, source)
            else:
                run_id = write.start_run(conn, month, source, requested_run_id)
            if current():
                current().run_id = run_id
            try:
                print(f"Started run: {run_id}", file=sys.stderr, flush=True)
                def notify(phase, pct):
                    write.progress(conn, run_id, phase, pct)
                notify("Memuat sumber", 5)
                if load_records is not None:
                    records = load_records()
                    frame = normalize_records(records)
                    del records
                else:
                    frame = load_frame()
                write.validate_month(frame, month)
                checked = rows.build(frame, notify)
                report = reports.build(checked, notify)
                notify("Menyimpan hasil", 90)
                write.publish(conn, run_id, checked, report)
                return run_id
            except BaseException as exc:
                try:
                    # Store only the exception class: source/driver messages may contain secrets.
                    write.fail_run(conn, run_id, type(exc).__name__)
                except Exception:
                    pass  # Recovery under the next lock will identify interrupted runs.
                raise
    finally:
        conn.close()


def parse_month(value):
    try:
        month = datetime.strptime(value, "%Y-%m").date()
        if month.strftime("%Y-%m") != value:
            raise ValueError
        return month
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Gunakan bulan YYYY-MM, misalnya 2026-08.") from exc


def parse_run_id(value):
    try:
        return str(UUID(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise argparse.ArgumentTypeError("run_id harus berupa UUID.") from exc


def _normalize_month_records(records, month, source):
    frame = file_loader.normalize(records)
    if source == "hubnet":
        origin = f"API HUBNET {month:%Y-%m}"
    else:
        origin = f"Berkas sumber {source}"
    return file_loader.periksa_siap_diperiksa(frame, asal=origin)


def load_hubnet_month(month):
    """Extract one complete monthly response; transform only in the worker."""
    records = hubnet_client.fetch_month(month.strftime("%Y-%m"))
    return _normalize_month_records(records, month, "hubnet")


@action("ingest.file_loader.load_raw")
def load_file_records(path):
    """Read parsed source records without normalizing them first."""
    with span("ingest.file_loader.load.with_open"), open(path, encoding="utf-8") as source_file:
        return json.load(source_file)


def invoke(month):
    """API adapter: execute the existing one-shot worker in a separate process."""
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--month", month.strftime("%Y-%m"), "--hubnet"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode == 2:
        raise write.WorkerBusy("Worker lain masih berjalan.")
    if result.returncode:
        raise RuntimeError("Worker gagal; periksa status run di MySQL.")
    for line in result.stdout.splitlines():
        if line.startswith(("Published run: ", "Ingested run: ")):
            run_id_text = line.removeprefix("Published run: ").removeprefix("Ingested run: ").split()[0]
            return str(UUID(run_id_text))
    raise RuntimeError("Worker selesai tanpa identitas run terbit.")


def _main(argv=None):
    parser = argparse.ArgumentParser(description="Ambil dan periksa satu bulan, lalu publikasikan ke MySQL.")
    parser.add_argument("--month", required=True, type=parse_month)
    parser.add_argument("--run-id", type=parse_run_id)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="Ekspor lokal satu bulan yang sudah tersedia.")
    source.add_argument("--hubnet", action="store_true", help="Ambil satu bulan dari HUBNET_BASE_URL lewat HTTP.")
    with span("prepare.arguments"):
        args = parser.parse_args(argv)
        current().month = args.month.strftime("%Y-%m")
    with span("prepare.configuration"):
        source_name = "hubnet" if args.hubnet else "file"
    try:
        if args.hubnet:
            load_records = lambda: hubnet_client.fetch_month(args.month.strftime("%Y-%m"))
            normalize_records = lambda records: _normalize_month_records(records, args.month, "hubnet")
        else:
            load_records = lambda: load_file_records(args.file)
            normalize_records = lambda records: _normalize_month_records(records, args.month, args.file)
        result = run(args.month, None, source=source_name, run_id=args.run_id,
                     load_records=load_records, normalize_records=normalize_records)
        if isinstance(result, dict):
            run_id = str(UUID(result["run_id"]))
            print(f"Ingested run: {run_id} status=ingested")
        else:
            run_id = str(UUID(result))
            print(f"Published run: {run_id}")
        return 0
    except write.RunAlreadyExists as exc:
        run_id = exc.run["run_id"]
        status = exc.run["status"]
        print(f"Existing run: {run_id} status={status}")
        return 0 if status in ("published", "superseded") else 1
    except write.RunIdConflict:
        print("Worker gagal (RunIdConflict); run_id sudah dipakai untuk bulan lain.", file=sys.stderr)
        return 1
    except write.WorkerBusy:
        print("Worker lain masih berjalan.", file=sys.stderr)
        return 2
    except Exception as exc:
        if connection.split_enabled():
            from db import source as source_store

            if isinstance(exc, source_store.RunAlreadyExists):
                existing = exc.run
                run_id = str(UUID(existing["run_id"]))
                status = existing["status"]
                if status == "completed":
                    print(f"Ingested run: {run_id} status=ingested")
                    return 0
                print(f"Existing run: {run_id} status={status}")
                return 1
            if isinstance(exc, source_store.RunIdConflict):
                print("Worker gagal (RunIdConflict); run_id sudah dipakai untuk bulan atau sumber lain.", file=sys.stderr)
                return 1
        print(f"Worker gagal ({type(exc).__name__}); hasil publik lama dipertahankan bila publikasi belum selesai.", file=sys.stderr)
        return 1


def main(argv=None):
    with Trace(config.RESULTS_DIR / "etl-traces", "unselected") as trace:
        with span("etl.attempt") as info:
            code = _main(argv)
            trace.exit_code = code
            info["returncode"] = code
            return code


if __name__ == "__main__":
    raise SystemExit(main())
