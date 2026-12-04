import argparse
from collections.abc import Callable, Sequence
from datetime import date
import functools
import json
import logging
import sys
import time
from typing import Any
from uuid import UUID, uuid4

import mysql.connector
import pandas as pd

from checker import reports, rules
import config
import ingest
from store import db, source as source_store, write

logger = logging.getLogger(__name__)


# --- VALIDATION & SINGLE-PASS PIPELINE ---

# Function to enforce non-empty single-month flight dates, because publishing empty or cross-month data corrupts history
def validate_month(frame: pd.DataFrame, month: date) -> None:
    if frame.empty:
        raise ValueError("Sumber kosong: hasil lama dipertahankan; kebijakan data kosong belum ditetapkan.")
    dates = frame["FLT_DATE"].dropna()
    if dates.empty:
        raise ValueError("Tidak ada tanggal terbaca untuk memverifikasi bulan sumber.")
    if ((dates.dt.year != month.year) | (dates.dt.month != month.month)).any():
        raise ValueError("Sumber memuat tanggal di luar bulan yang diminta.")


# Function to run rules/reports on a validated frame and publish atomically to DB2, because run and rebuild share this step
def _evaluate_and_publish(db2: Any, target_run_id: str, frame: pd.DataFrame) -> None:
    report_progress = functools.partial(write.progress, db2, target_run_id)
    checked = rules.build(frame, report_progress)
    report = reports.build(checked, report_progress)
    flight_rows, summary_rows = reports.build_payloads(checked, report, target_run_id)
    write.publish(db2, target_run_id, flight_rows, summary_rows, len(checked.frame), report["sumber_stempel"])


# Function to execute one single-pass ETL run archiving DB1 first then publishing DB2, because DB2 outages must never block raw intake
def run(
    month: date,
    load_records: Callable[[], list[dict[str, Any]]],
    source: str = "file",
    connect: Callable[[str], Any] | None = None,
    run_id: str | None = None,
    on_started: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    if not callable(load_records):
        raise TypeError("load_records must be callable.")

    month_date = config.parse_month(month)
    canonical_id = config.parse_run_id(run_id) if run_id is not None else str(uuid4())
    connector = db.connect if connect is None else connect

    # Stage 1: Archive raw payload to DB1 first before touching DB2.
    db1 = connector("source")
    db1_lock: str | None = None
    try:
        db1_lock = db.acquire_lock(db1)
        source_store.recover_interrupted(db1)
        if on_started is not None:
            on_started({
                "run_id": canonical_id, "month": month_date.strftime("%Y-%m"), "status": "running",
                "running": True, "pct": 5, "fase": "Menyimpan data sumber", "error": None, "result_available": False,
            })

        try:
            raw_records = load_records()
            origin = f"API HUBNET {month_date:%Y-%m}" if source == "hubnet" else f"Berkas sumber {source}"
            frame = ingest.check_ready(ingest.normalize(raw_records), origin=origin)
            validate_month(frame, month_date)
            encoded = [json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) for row in raw_records]
            del raw_records
            source_store.save_run(db1, canonical_id, month_date, source, encoded)
            del encoded
        except BaseException as exc:
            # Record failure on DB2 if reachable, without hiding the original DB1/fetch error if DB2 is down.
            db2_err: Any = None
            db2_err_lock: str | None = None
            try:
                db2_err = connector("dashboard_writer")
                db2_err_lock = db.acquire_lock(db2_err)
                started_err = write.start_run(db2_err, canonical_id, month_date, source)
                if started_err["status"] == "running":
                    write.fail_run(db2_err, canonical_id, type(exc).__name__)
            except (mysql.connector.Error, db.WorkerBusy, db.DatabaseConfigurationError, OSError, RuntimeError) as cleanup_exc:
                logger.warning("Dashboard failed-run cleanup skipped (%s).", type(cleanup_exc).__name__)
            finally:
                if db2_err is not None:
                    if db2_err_lock is not None:
                        db.release_lock(db2_err, db2_err_lock)
                    db2_err.close()
            raise
    finally:
        if db1_lock is not None:
            db.release_lock(db1, db1_lock)
        db1.close()

    # Stage 2: Evaluate in memory and publish atomically to DB2.
    db2 = connector("dashboard_writer")
    db2_lock: str | None = None
    try:
        db2_lock = db.acquire_lock(db2)
        write.recover_interrupted(db2)
        started = write.start_run(db2, canonical_id, month_date, source)
        if started["status"] != "running":
            return started

        try:
            _evaluate_and_publish(db2, canonical_id, frame)
        except BaseException as exc:
            try:
                write.fail_run(db2, canonical_id, type(exc).__name__)
            except (mysql.connector.Error, OSError, RuntimeError) as cleanup_exc:
                logger.warning("Dashboard failed-run cleanup skipped (%s).", type(cleanup_exc).__name__)
            raise
    finally:
        if db2_lock is not None:
            db.release_lock(db2, db2_lock)
        db2.close()

    # Stage 3: Prune older same-month payloads in DB1 now that DB2 publish succeeded.
    db1_prune = connector("source")
    prune_lock: str | None = None
    try:
        prune_lock = db.acquire_lock(db1_prune)
        source_store.prune_older_payloads(db1_prune, month_date, canonical_id)
    except (mysql.connector.Error, db.WorkerBusy, OSError) as prune_exc:
        logger.warning("DB1 payload prune deferred (%s).", type(prune_exc).__name__)
    finally:
        if prune_lock is not None:
            db.release_lock(db1_prune, prune_lock)
        db1_prune.close()

    return {
        "run_id": canonical_id, "month": month_date.strftime("%Y-%m"), "status": "published",
        "running": False, "pct": 100, "fase": "Selesai", "error": None, "result_available": True,
    }


# Function to rebuild DB2 directly from intact DB1 raw archives without calling Hubnet or modifying DB1
def rebuild(
    *,
    month: date | None = None,
    all_months: bool = False,
    force: bool = False,
    connect: Callable[[str], Any] | None = None,
) -> list[dict[str, Any]]:
    if (month is None and not all_months) or (month is not None and all_months):
        raise ValueError("Pilih tepat satu target: month atau all_months=True.")

    month_date = config.parse_month(month) if month is not None else None
    connector = db.connect if connect is None else connect

    db2 = connector("dashboard_writer")
    db2_lock: str | None = None
    try:
        db2_lock = db.acquire_lock(db2)
        write.recover_interrupted(db2)

        db1 = connector("source")
        db1_lock: str | None = None
        try:
            db1_lock = db.acquire_lock(db1)
            archives = source_store.list_latest_completed(db1, month=month_date)
            if not archives:
                raise db.MissingReport("Tidak ada arsip completed aktif di DB1 untuk di-rebuild.")

            results: list[dict[str, Any]] = []
            for archive in archives:
                src_run_id = archive["run_id"]
                target_month = archive["period_month"]
                source_name = archive["source"]

                started = write.start_run(db2, src_run_id, target_month, source_name)
                if started["status"] != "running":
                    if not force:
                        results.append(started)
                        continue
                    target_run_id = str(uuid4())
                    started = write.start_run(db2, target_run_id, target_month, source_name)
                else:
                    target_run_id = src_run_id

                try:
                    encoded_payloads = source_store.load_records(db1, src_run_id)
                    raw_records = [json.loads(item) for item in encoded_payloads]
                    frame = ingest.check_ready(ingest.normalize(raw_records), origin=f"Arsip DB1 {target_month:%Y-%m}")
                    validate_month(frame, target_month)
                    _evaluate_and_publish(db2, target_run_id, frame)
                except BaseException as exc:
                    try:
                        write.fail_run(db2, target_run_id, type(exc).__name__)
                    except (mysql.connector.Error, OSError, RuntimeError) as cleanup_exc:
                        logger.warning("Dashboard failed-run cleanup skipped (%s).", type(cleanup_exc).__name__)
                    raise

                results.append({
                    "run_id": target_run_id, "month": target_month.strftime("%Y-%m"), "status": "published",
                    "running": False, "pct": 100, "fase": "Selesai", "error": None, "result_available": True,
                })
            return results
        finally:
            if db1_lock is not None:
                db.release_lock(db1, db1_lock)
            db1.close()
    finally:
        if db2_lock is not None:
            db.release_lock(db2, db2_lock)
        db2.close()


# Function to claim and execute the oldest queued DB2 run via DB1-first flow, because etl-api only queues runs
def run_queued_once(*, connect: Callable[[str], Any] | None = None) -> dict[str, Any] | None:
    connector = db.connect if connect is None else connect
    db2 = connector("dashboard_writer")
    db2_lock: str | None = None
    try:
        db2_lock = db.acquire_lock(db2)
        write.recover_interrupted(db2)
        queued = write.claim_next_queued(db2)
    finally:
        if db2_lock is not None:
            db.release_lock(db2, db2_lock)
        db2.close()

    if queued is None:
        return None

    target_month = config.parse_month(queued["period_month"])
    load_records = functools.partial(ingest.fetch_month, target_month.strftime("%Y-%m"))
    return run(
        target_month, load_records, source=str(queued["source"]), connect=connect, run_id=str(queued["run_id"]),
    )


# --- CLI HELPERS & ENTRYPOINT ---

# Function to parse --month into a month-start date, because argparse needs ArgumentTypeError for clean CLI messages
def parse_month(value: str) -> date:
    try:
        return config.parse_month(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Gunakan bulan YYYY-MM, misalnya 2026-08.") from exc


# Function to run the single-pass Cron worker CLI or DB1->DB2 rebuild and map outcomes to exit codes
def main(argv: Sequence[str] | None = None) -> int:
    config.load_env(refresh=True)
    parser = argparse.ArgumentParser(description="Jalankan satu siklus ETL bulanan atau rebuild DB2 dari arsip DB1.")
    parser.add_argument("--month", type=parse_month, help="Bulan target YYYY-MM.")
    parser.add_argument("--run-id", type=config.parse_run_id)
    parser.add_argument("--all-months", action="store_true", help="Rebuild seluruh bulan aktif terbaru di DB1.")
    parser.add_argument("--force", action="store_true", help="Paksa rebuild dengan run_id baru walau DB2 sudah punya run tersebut.")
    parser.add_argument("--poll-seconds", type=float, default=2.0, help="Jeda polling antrean DB2 dalam detik untuk --serve.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="Ekspor lokal satu bulan yang sudah tersedia.")
    source.add_argument("--hubnet", action="store_true", help="Ambil satu bulan dari HUBNET_BASE_URL lewat HTTP.")
    source.add_argument("--rebuild", action="store_true", help="Bangun ulang DB2 dari arsip mentah DB1 tanpa memanggil HUBNET.")
    source.add_argument("--serve", action="store_true", help="Jalankan worker antrean DB2 secara terus-menerus tanpa port.")
    args = parser.parse_args(argv)

    if args.poll_seconds <= 0:
        parser.error("--poll-seconds harus lebih dari 0.")
    if args.serve:
        if args.month is not None or args.run_id is not None or args.all_months or args.force:
            parser.error("--serve tidak menerima --month, --run-id, --all-months, atau --force.")
    elif args.rebuild:
        if (args.month is None and not args.all_months) or (args.month is not None and args.all_months):
            parser.error("--rebuild mewajibkan tepat satu antara --month YYYY-MM atau --all-months.")
        if args.run_id is not None:
            parser.error("--run-id tidak dapat dipakai bersama --rebuild.")
    else:
        if args.month is None:
            parser.error("--month YYYY-MM wajib untuk --file maupun --hubnet.")
        if args.all_months or args.force:
            parser.error("--all-months dan --force hanya untuk mode --rebuild.")

    try:
        if args.serve:
            logger.info("Starting portless DB2 queue worker (poll=%.2fs).", args.poll_seconds)
            while True:
                try:
                    outcome = run_queued_once()
                except (db.WorkerBusy, mysql.connector.Error, OSError) as exc:
                    logger.warning("Queue worker wait/retry (%s).", type(exc).__name__)
                    time.sleep(args.poll_seconds)
                    continue
                except Exception as exc:
                    logger.warning("Queue worker run failed (%s).", type(exc).__name__)
                    time.sleep(args.poll_seconds)
                    continue
                if outcome is None:
                    time.sleep(args.poll_seconds)

        if args.rebuild:
            rebuilt = rebuild(month=args.month, all_months=args.all_months, force=args.force)
            for item in rebuilt:
                print(f"Rebuild: {item['month']} run={UUID(item['run_id'])} status={item['status']}")
            all_ok = all(item["status"] in ("published", "superseded") for item in rebuilt)
            return 0 if all_ok else 1

        target_month = args.month
        if target_month is None:
            parser.error("--month YYYY-MM wajib untuk --file maupun --hubnet.")
        source_name = "hubnet" if args.hubnet else "file"

        def load_records() -> list[dict[str, Any]]:
            if args.hubnet:
                return ingest.fetch_month(target_month.strftime("%Y-%m"))
            with open(str(args.file), encoding="utf-8") as source_file:
                data: list[dict[str, Any]] = json.load(source_file)
                return data

        result = run(target_month, load_records, source=source_name, run_id=args.run_id)
        print(f"Run: {UUID(result['run_id'])} status={result['status']}")
        return 0 if result["status"] in ("published", "superseded") else 1
    except KeyboardInterrupt:
        return 0
    except db.WorkerBusy:
        print("Worker lain masih berjalan.", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Worker gagal ({type(exc).__name__}); hasil publik lama dipertahankan.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
