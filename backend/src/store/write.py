from datetime import date
from typing import Any

import config
from store import db

BATCH_SIZE = 500


# --- CRASH CLEANUP & RUN LIFECYCLE ---

# Function to mark abandoned running DB2 runs as failed under worker_lock, because crashed workers leave stale rows
def recover_interrupted(conn: Any) -> int:
    db.assert_lock(conn)
    db.execute(
        conn,
        "UPDATE runs SET status='failed',finished_at=UTC_TIMESTAMP(6),phase='Gagal',error_message='InterruptedRun' WHERE status='running'",
    )
    affected = db.execute(conn, "SELECT ROW_COUNT()")[0][0]
    conn.commit()
    return int(affected)


# Function to register or inspect one DB2 run_id under worker_lock, because triggers must be idempotent
def start_run(conn: Any, run_id: str, month: date, source: str) -> dict[str, Any]:
    db.assert_lock(conn)
    existing = db.execute(
        conn,
        "SELECT run_id,period_month,source,status,phase,progress_pct,error_message,payload_deleted_at "
        "FROM runs WHERE run_id=%s FOR UPDATE",
        (run_id,),
    )
    if existing:
        ex_id, ex_month, ex_source, ex_status, ex_phase, ex_pct, ex_error, deleted_at = existing[0]
        if ex_month != month or ex_source != source:
            raise db.RunConflict("run_id sudah dipakai untuk bulan atau sumber lain.")
        if ex_status == "queued":
            db.execute(
                conn,
                "UPDATE runs SET status='running', started_at=UTC_TIMESTAMP(6), phase='Memulai pemeriksaan', progress_pct=5 "
                "WHERE run_id=%s AND status='queued'",
                (run_id,),
            )
            conn.commit()
            return {
                "run_id": ex_id, "month": ex_month.strftime("%Y-%m"), "status": "running",
                "running": True, "pct": 5, "fase": "Memulai pemeriksaan", "error": None, "result_available": False,
            }
        return {
            "run_id": ex_id, "month": ex_month.strftime("%Y-%m"), "status": ex_status,
            "running": ex_status == "running", "pct": int(ex_pct), "fase": ex_phase, "error": ex_error,
            "result_available": ex_status in ("published", "superseded") and deleted_at is None,
        }

    db.execute(
        conn,
        "INSERT INTO runs (run_id,period_month,source,status,started_at,finished_at,published_at,"
        "phase,progress_pct,error_message,schema_version,record_count) "
        "VALUES (%s,%s,%s,'running',UTC_TIMESTAMP(6),NULL,NULL,'Memulai pemeriksaan',5,NULL,%s,0)",
        (run_id, month, source, config.SCHEMA_VERSION),
    )
    conn.commit()
    return {
        "run_id": run_id, "month": month.strftime("%Y-%m"), "status": "running",
        "running": True, "pct": 5, "fase": "Memulai pemeriksaan", "error": None,
        "result_available": False,
    }


# Function to claim the oldest queued run from DB2 under worker_lock using SKIP LOCKED, because portless workers pull jobs from DB2
def claim_next_queued(conn: Any) -> dict[str, Any] | None:
    db.assert_lock(conn)
    rows = db.execute(
        conn,
        "SELECT run_id, period_month, source FROM runs "
        "WHERE status='queued' ORDER BY started_at ASC, run_id ASC LIMIT 1 FOR UPDATE SKIP LOCKED",
    )
    if not rows:
        return None
    queued_id, period_month, source = rows[0]
    return {"run_id": queued_id, "period_month": period_month, "source": source}


# Function to update phase and percent on an active DB2 run, because UI status polls live progress
def progress(conn: Any, run_id: str, phase: str, pct: int) -> None:
    db.assert_lock(conn)
    db.execute(conn, "UPDATE runs SET phase=%s, progress_pct=%s WHERE run_id=%s AND status='running'", (phase, pct, run_id))
    conn.commit()


# Function to transition an active DB2 run to failed after rolling back partial writes, because errors must surface cleanly
def fail_run(conn: Any, run_id: str, message: str) -> None:
    conn.rollback()
    db.assert_lock(conn)
    db.execute(
        conn,
        "UPDATE runs SET status='failed', finished_at=UTC_TIMESTAMP(6), phase='Gagal', error_message=%s "
        "WHERE run_id=%s AND status='running'",
        (message[:255], run_id),
    )
    conn.commit()


# --- ATOMIC DB2 PUBLISH ---

# Function to atomically replace prior month data and publish one completed run, because readers expect all-or-nothing snapshots
def publish(
    conn: Any, run_id: str, flight_rows: list[tuple[Any, ...]],
    summary_rows: list[tuple[Any, ...]], record_count: int, source_stamp: str,
) -> None:
    db.assert_lock(conn)
    try:
        current = db.execute(conn, "SELECT status, period_month FROM runs WHERE run_id=%s FOR UPDATE", (run_id,))
        if not current or current[0][0] != "running":
            raise ValueError("Run tidak ada atau sudah selesai; tidak boleh ditulis ulang.")
        month = current[0][1]

        flight_cols = (
            "run_id,row_no,source_id,source_ref_id,airline_code,flight_number,flight_date,"
            "origin_code,destination_code,is_complete,content_label,is_duplicate,is_finding,duplicate_group,row_result"
        )
        flight_sql = f"INSERT INTO flights ({flight_cols}) VALUES ({','.join(['%s'] * 15)})"
        summary_sql = "INSERT INTO summaries (run_id,summary_key,scope,airline_code,summary_date,payload) VALUES (%s,%s,%s,%s,%s,%s)"

        old_ids = [row[0] for row in db.execute(
            conn, "SELECT run_id FROM runs WHERE period_month=%s AND run_id<>%s ORDER BY run_id", (month, run_id)
        )]
        for table in ("flights", "summaries"):
            for offset in range(0, len(old_ids), BATCH_SIZE):
                batch = tuple(old_ids[offset:offset + BATCH_SIZE])
                db.execute(conn, f"DELETE FROM {table} WHERE run_id IN ({','.join(['%s'] * len(batch))})", batch)
        db.execute(
            conn,
            "UPDATE runs SET payload_deleted_at=COALESCE(payload_deleted_at,UTC_TIMESTAMP(6)) "
            "WHERE period_month=%s AND run_id<>%s AND status IN ('published','superseded')",
            (month, run_id),
        )

        targets = (("flights", flight_sql, flight_rows), ("summaries", summary_sql, summary_rows))
        for _table, sql, records in targets:
            for offset in range(0, len(records), BATCH_SIZE):
                db.execute(conn, sql, records[offset:offset + BATCH_SIZE], many=True)
        for table, _sql, records in targets:
            if db.execute(conn, f"SELECT COUNT(*) FROM {table} WHERE run_id=%s", (run_id,))[0][0] != len(records):
                raise ValueError("Rekonsiliasi jumlah hasil gagal.")

        db.execute(conn, "UPDATE runs SET status='superseded' WHERE period_month=%s AND status='published'", (month,))
        db.execute(
            conn,
            "UPDATE runs SET status='published', phase='Selesai', progress_pct=100, finished_at=UTC_TIMESTAMP(6), "
            "published_at=UTC_TIMESTAMP(6), record_count=%s, source_stamp=%s WHERE run_id=%s AND status='running'",
            (record_count, source_stamp, run_id),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
