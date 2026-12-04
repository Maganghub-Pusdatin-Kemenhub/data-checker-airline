from collections.abc import Sequence
from datetime import date
import logging
from typing import Any
from uuid import UUID

import mysql.connector

from store import db

logger = logging.getLogger(__name__)
INSERT_BATCH_SIZE = 500


# --- DB1 CRASH CLEANUP & ARCHIVE ---

# Function to close abandoned running source_runs rows under DB1 lock, because crashed workers cannot clean up
def recover_interrupted(conn: Any) -> int:
    db.assert_lock(conn)
    db.execute(
        conn,
        "UPDATE source_runs SET status='failed',finished_at=UTC_TIMESTAMP(6),record_count=0,error_message='InterruptedRun' WHERE status='running'",
    )
    affected = db.execute(conn, "SELECT ROW_COUNT()")[0][0]
    conn.commit()
    return int(affected)


# Function to persist one raw source batch into DB1 under worker_lock, because DB1 archives immutable JSON inputs
def save_run(conn: Any, run_id: str, month: date, source: str, encoded_records: Sequence[str]) -> dict[str, Any]:
    if not source or len(source) > 32:
        raise ValueError("source harus berisi 1 sampai 32 karakter.")
    if not encoded_records:
        raise ValueError("Sumber kosong: tidak ada record untuk disimpan ke DB1.")

    db.assert_lock(conn)

    # Check whether this run_id already exists in DB1 before inserting a new receipt.
    existing = db.execute(
        conn,
        "SELECT run_id,period_month,source,status,record_count FROM source_runs WHERE run_id=%s",
        (run_id,),
    )
    if existing:
        ex_id, ex_month, ex_source, ex_status, ex_count = existing[0]
        if ex_month != month or ex_source != source:
            raise db.RunConflict("run_id sudah dipakai untuk bulan atau sumber lain.")
        if ex_status == "completed":
            return {
                "run_id": str(UUID(str(ex_id))),
                "month": ex_month.strftime("%Y-%m"),
                "source": ex_source,
                "status": ex_status,
                "record_count": int(ex_count),
            }
        raise db.RunConflict(f"Source run {run_id} sudah berstatus {ex_status}.")

    # Record running receipt first, then batch-insert payloads and commit completed count.
    db.execute(
        conn,
        "INSERT INTO source_runs (run_id,period_month,source,status,started_at,finished_at,record_count) "
        "VALUES (%s,%s,%s,'running',UTC_TIMESTAMP(6),NULL,0)",
        (run_id, month, source),
    )
    conn.commit()

    try:
        sql = "INSERT INTO source_records (run_id,row_no,payload) VALUES (%s,%s,%s)"
        for offset in range(0, len(encoded_records), INSERT_BATCH_SIZE):
            batch = [(run_id, offset + idx + 1, item) for idx, item in enumerate(encoded_records[offset:offset + INSERT_BATCH_SIZE])]
            db.execute(conn, sql, batch, many=True)
        db.execute(
            conn,
            "UPDATE source_runs SET status='completed',finished_at=UTC_TIMESTAMP(6),record_count=%s "
            "WHERE run_id=%s AND status='running'",
            (len(encoded_records), run_id),
        )
        conn.commit()
    except BaseException as exc:
        try:
            conn.rollback()
            db.execute(
                conn,
                "UPDATE source_runs SET status='failed',finished_at=UTC_TIMESTAMP(6),"
                "record_count=0,error_message=%s WHERE run_id=%s AND status='running'",
                (type(exc).__name__, run_id),
            )
            conn.commit()
        except (mysql.connector.Error, OSError) as cleanup_exc:
            logger.warning("Source failed-run cleanup skipped (%s).", type(cleanup_exc).__name__)
        raise

    return {
        "run_id": run_id, "month": month.strftime("%Y-%m"),
        "source": source, "status": "completed", "record_count": len(encoded_records),
    }


# Function to prune older same-month raw payloads in DB1 after DB2 publish succeeds, keeping source_runs metadata
def prune_older_payloads(conn: Any, month: date, keep_run_id: str) -> int:
    db.assert_lock(conn)
    older = db.execute(
        conn,
        "SELECT run_id FROM source_runs WHERE period_month=%s AND status='completed' "
        "AND payload_deleted_at IS NULL AND run_id<>%s",
        (month, keep_run_id),
    )
    if not older:
        return 0

    retired = 0
    for offset in range(0, len(older), INSERT_BATCH_SIZE):
        batch = tuple(item[0] for item in older[offset:offset + INSERT_BATCH_SIZE])
        placeholders = ",".join(["%s"] * len(batch))
        db.execute(conn, f"DELETE FROM source_records WHERE run_id IN ({placeholders})", batch)
        db.execute(
            conn,
            f"UPDATE source_runs SET payload_deleted_at=UTC_TIMESTAMP(6), replaced_by_run_id=%s "
            f"WHERE run_id IN ({placeholders}) AND payload_deleted_at IS NULL",
            (keep_run_id, *batch),
        )
        retired += len(batch)
    conn.commit()
    return retired


# --- DB1 ARCHIVE READS (DISASTER RECOVERY) ---

# Function to list the newest intact source_runs archive per month in DB1, because rebuild needs valid sources
def list_latest_completed(conn: Any, month: date | None = None) -> list[dict[str, Any]]:
    clauses = ["status='completed'", "payload_deleted_at IS NULL"]
    params: list[Any] = []
    if month is not None:
        clauses.append("period_month=%s")
        params.append(month)

    sql = (
        "SELECT run_id,period_month,source,record_count,ingest_sequence "
        "FROM source_runs WHERE " + " AND ".join(clauses) + " "
        "ORDER BY period_month ASC, ingest_sequence DESC"
    )
    rows = db.execute(conn, sql, tuple(params))

    # Keep only the highest ingest_sequence row for each period_month.
    latest_by_month: list[dict[str, Any]] = []
    seen_months: set[date] = set()
    for run_id, period_month, run_source, record_count, ingest_sequence in rows:
        if period_month in seen_months:
            continue
        seen_months.add(period_month)
        latest_by_month.append({
            "run_id": str(UUID(str(run_id))), "period_month": period_month,
            "month": period_month.strftime("%Y-%m"), "source": str(run_source),
            "record_count": int(record_count), "ingest_sequence": int(ingest_sequence),
        })
    return latest_by_month


# Function to read raw JSON payloads for one intact DB1 run and verify count, because rebuild must never use partial data
def load_records(conn: Any, run_id: str) -> list[str]:
    meta = db.execute(
        conn,
        "SELECT status,payload_deleted_at,record_count FROM source_runs WHERE run_id=%s",
        (run_id,),
    )
    if not meta:
        raise db.MissingReport(f"Source run {run_id} tidak ditemukan di DB1.")

    status, payload_deleted_at, expected_count = meta[0]
    if status != "completed":
        raise ValueError(f"Source run {run_id} berstatus {status}, bukan completed.")
    if payload_deleted_at is not None:
        raise db.ReplacedReport(f"Payload source run {run_id} sudah dihapus di DB1.")

    rows = db.execute(conn, "SELECT payload FROM source_records WHERE run_id=%s ORDER BY row_no ASC", (run_id,))
    payloads: list[str] = []
    for (payload,) in rows:
        if isinstance(payload, (bytes, bytearray)):
            payloads.append(bytes(payload).decode("utf-8"))
        else:
            payloads.append(str(payload))

    if len(payloads) != int(expected_count):
        raise ValueError(f"Jumlah payload DB1 ({len(payloads)}) tidak cocok record_count ({int(expected_count)}).")
    return payloads
