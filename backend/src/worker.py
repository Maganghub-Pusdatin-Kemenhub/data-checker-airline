"""One-shot worker. HTTP adapters and source normalization remain separate."""

import argparse
from datetime import datetime
import sys
import subprocess
from pathlib import Path
from uuid import UUID

from db import connection, write
from etl_trace import Trace, TimedConnection, span, current
import config
from ingest import file_loader, hubnet_client
from pipeline import reports, rows


def run(month, load_frame, source="file", connect=connection.connect):
    """Inject a normalized-frame loader; never invoke check_service's JSON writes."""
    with span("mysql.connect"):
        conn = connect()
        if current():
            conn = TimedConnection(conn)
    run_id = None
    try:
        with write.worker_lock(conn):
            write.recover_interrupted(conn)
            run_id = write.start_run(conn, month, source)
            if current():
                current().run_id = run_id
            try:
                print(f"Started run: {run_id}", file=sys.stderr, flush=True)
                def notify(phase, pct):
                    write.progress(conn, run_id, phase, pct)
                notify("Memuat sumber", 5)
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


def load_hubnet_month(month):
    """Extract one complete monthly response; transform only in the worker."""
    records = hubnet_client.fetch_month(month.strftime("%Y-%m"))
    frame = file_loader.normalize(records)
    return file_loader.periksa_siap_diperiksa(frame, asal=f"API HUBNET {month:%Y-%m}")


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
        if line.startswith("Published run: "):
            return str(UUID(line.removeprefix("Published run: ").strip()))
    raise RuntimeError("Worker selesai tanpa identitas run terbit.")


def _main(argv=None):
    parser = argparse.ArgumentParser(description="Ambil dan periksa satu bulan, lalu publikasikan ke MySQL.")
    parser.add_argument("--month", required=True, type=parse_month)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="Ekspor lokal satu bulan yang sudah tersedia.")
    source.add_argument("--hubnet", action="store_true", help="Ambil satu bulan dari HUBNET_BASE_URL lewat HTTP.")
    with span("prepare.arguments"):
        args = parser.parse_args(argv)
        current().month = args.month.strftime("%Y-%m")
    with span("prepare.configuration"):
        source_name = "hubnet" if args.hubnet else "file"
    try:
        loader = (lambda: load_hubnet_month(args.month)) if args.hubnet else (lambda: file_loader.load(args.file))
        run_id = run(args.month, loader, source=source_name)
        print(f"Published run: {run_id}")
        return 0
    except write.WorkerBusy:
        print("Worker lain masih berjalan.", file=sys.stderr)
        return 2
    except Exception as exc:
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
