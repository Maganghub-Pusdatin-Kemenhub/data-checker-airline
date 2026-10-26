"""One-shot worker. HTTP adapters and source normalization remain separate."""

import argparse
from datetime import datetime
import sys

from db import connection, write
from ingest import file_loader
from pipeline import reports, rows


def run(month, load_frame, source="file", connect=connection.connect):
    """Inject a normalized-frame loader; never invoke check_service's JSON writes."""
    conn = connect()
    run_id = None
    try:
        with write.worker_lock(conn):
            write.recover_interrupted(conn)
            run_id = write.start_run(conn, month, source)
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


def main(argv=None):
    parser = argparse.ArgumentParser(description="Periksa satu bulan ke MySQL; tidak mengubah jalur API/JSON.")
    parser.add_argument("--month", required=True, type=parse_month)
    parser.add_argument("--file", required=True, help="Ekspor lokal satu bulan yang sudah tersedia.")
    args = parser.parse_args(argv)
    try:
        run_id = run(args.month, lambda: file_loader.load(args.file))
        print(f"Published run: {run_id}")
        return 0
    except write.WorkerBusy:
        print("Worker lain masih berjalan.", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Worker gagal ({type(exc).__name__}); hasil publik lama dipertahankan bila publikasi belum selesai.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
