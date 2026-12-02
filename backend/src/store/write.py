from collections.abc import Generator
from contextlib import contextmanager
from datetime import date, datetime
import hashlib
import json
import logging
import math
from typing import Any, cast
from uuid import uuid4

import mysql.connector
import pandas as pd

from checker.labels import KEY
from checker.rows import CheckedRows
import config
from store.errors import (
    RunAlreadyExists as RunAlreadyExists,
    RunIdConflict as RunIdConflict,
    WorkerBusy as WorkerBusy,
)

logger = logging.getLogger(__name__)


# --- ERRORS & LOW-LEVEL DB HELPERS ---


# Function to execute one query or batch statement on a cursor, because callers share result-fetching rules
def execute(conn: Any, sql: str, params: Any = (), many: bool = False) -> list[Any]:
    with conn.cursor() as cur:
        if many:
            if params:
                cur.executemany(sql, params)
        else:
            cur.execute(sql, params)
        rows: list[Any] = cur.fetchall() if cur.with_rows else []
        return rows


# Function to derive the schema-scoped MySQL worker lock name, because parallel test DBs share one MySQL server
def lock_name(conn: Any) -> str:
    database = str(execute(conn, "SELECT DATABASE()")[0][0])
    return "airline-worker:" + hashlib.sha256(database.encode()).hexdigest()[:48]


# Function to verify the current session still holds the worker lock, because lost connections void write authority
def assert_lock(conn: Any) -> None:
    held = execute(conn, "SELECT IS_USED_LOCK(%s) = CONNECTION_ID()", (lock_name(conn),))[0][0]
    if held != 1:
        raise RuntimeError("Koneksi ini tidak memegang pengunci worker.")


# Function to hold the exclusive MySQL GET_LOCK around write transactions, because only one worker may publish
@contextmanager
def worker_lock(conn: Any) -> Generator[None, None, None]:
    name = lock_name(conn)
    if execute(conn, "SELECT GET_LOCK(%s, 0)", (name,))[0][0] != 1:
        raise WorkerBusy("Worker lain masih berjalan; coba lagi setelah selesai.")
    try:
        yield
    finally:
        # Never reconnect: losing the session also loses publication authority.
        try:
            conn.rollback()
            execute(conn, "SELECT RELEASE_LOCK(%s)", (name,))
        except (mysql.connector.Error, OSError) as cleanup_exc:
            logger.warning("Worker lock cleanup skipped (%s).", type(cleanup_exc).__name__)


# --- RUN LIFECYCLE & FINGERPRINTS ---

# Function to fail leftover running rows on startup, because live lock ownership proves no worker is active
def recover_interrupted(conn: Any) -> None:
    assert_lock(conn)
    execute(
        conn,
        "UPDATE runs SET status='failed', finished_at=UTC_TIMESTAMP(6), "
        "phase='Terputus', error_message='Worker sebelumnya terputus sebelum publikasi.' WHERE status='running'",
    )
    conn.commit()


# Function to fetch one dashboard run status record, because workers and tests inspect progress by run_id
def get_run(conn: Any, run_id: object) -> dict[str, Any] | None:
    canonical_id = config.parse_run_id(run_id)
    rows = execute(
        conn,
        "SELECT run_id, period_month, source, status, phase, progress_pct, error_message "
        "FROM runs WHERE run_id=%s",
        (canonical_id,),
    )
    if not rows:
        return None
    row = rows[0]
    return {
        "run_id": row[0], "month": row[1].strftime("%Y-%m"), "source": row[2],
        "status": row[3], "phase": row[4], "pct": int(row[5]), "error": row[6],
    }


# Function to insert a new running row into runs, because every ETL execution starts with an auditable run_id
def start_run(conn: Any, month: date, source: str, run_id: object = None) -> str:
    assert_lock(conn)
    if month.day != 1:
        raise ValueError("Bulan harus berupa tanggal pertama bulan.")
    canonical_id = config.parse_run_id(run_id if run_id is not None else uuid4())
    execute(
        conn,
        "INSERT INTO runs (run_id, period_month, source, status, started_at, schema_version, "
        "input_digest, processing_digest, result_run_id) VALUES (%s,%s,%s,'running',UTC_TIMESTAMP(6),%s,NULL,NULL,NULL)",
        (canonical_id, month, source, config.SCHEMA_VERSION),
    )
    conn.commit()
    return canonical_id


# Function to update phase and percent on an active run, because UI status polls live progress
def progress(conn: Any, run_id: str, phase: str, pct: int) -> None:
    assert_lock(conn)
    execute(conn, "UPDATE runs SET phase=%s, progress_pct=%s WHERE run_id=%s AND status='running'", (phase, pct, run_id))
    conn.commit()


# Function to transition an active run to failed after rolling back partial writes, because errors must surface cleanly
def fail_run(conn: Any, run_id: str, message: str) -> None:
    conn.rollback()
    assert_lock(conn)
    execute(
        conn,
        "UPDATE runs SET status='failed', finished_at=UTC_TIMESTAMP(6), phase='Gagal', error_message=%s "
        "WHERE run_id=%s AND status='running'",
        (message, run_id),
    )
    conn.commit()


# --- PAYLOAD SERIALIZATION & PUBLISH ---

# Function to recursively sanitize pandas/numpy values into JSON primitives, because raw frames hold NA and NaT
def clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in cast(dict[Any, Any], value).items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in cast(list[Any] | tuple[Any, ...], value)]
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "item"):
        return clean(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


# Function to dump compact strict JSON with finite numbers only, because MySQL JSON rejects NaN and Inf
def as_json(value: Any) -> str:
    return json.dumps(clean(value), ensure_ascii=False, allow_nan=False, separators=(",", ":"))


# Function to coerce cleaned scalar values into optional text columns, because None must remain SQL NULL
def text(value: Any) -> str | None:
    value = clean(value)
    return None if value is None else str(value)


# Function to enforce non-empty single-month flight dates, because publishing empty or cross-month data corrupts history
def validate_month(frame: pd.DataFrame, month: date) -> None:
    if frame.empty:
        raise ValueError("Sumber kosong: hasil lama dipertahankan; kebijakan data kosong belum ditetapkan.")
    dates = frame["FLT_DATE"].dropna()
    if dates.empty:
        raise ValueError("Tidak ada tanggal terbaca untuk memverifikasi bulan sumber.")
    if ((dates.dt.year != month.year) | (dates.dt.month != month.month)).any():
        raise ValueError("Sumber memuat tanggal di luar bulan yang diminta.")


# Function to align checked rows, flags, nationalities, and summaries into SQL tuples, because publish writes four tables atomically
def payloads(
    checked: CheckedRows,
    report: dict[str, Any],
    run_id: str,
    *,
    include_source: bool = True,
    include_detail_tables: bool = True,
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    # Verify dataframe index and KPI counts match generated report arrays before building row tuples.
    frame, flags, nat = checked.frame, checked.flags, checked.nationalities
    submitted_codes = checked.submitted_airline_codes
    if not frame.index.equals(flags.index) or not frame.index.is_unique:
        raise ValueError("Indeks rekaman dan flag tidak sejajar.")
    is_finding = flags["IS_FINDING"]
    if report["kpis"]["total"] != len(frame) or report["kpis"]["total_findings"] != int(is_finding.sum()):
        raise ValueError("Jumlah ringkasan tidak cocok dengan rekaman.")

    positions = {idx: pos for pos, idx in enumerate(frame.index, 1)}
    display: list[Any] = report["display_rows"]
    if len(display) != len(frame):
        raise ValueError("Jumlah rincian laporan tidak cocok dengan rekaman.")

    # Build flight and flag rows, hashing duplicate group keys for airline-view isolation.
    flights: list[tuple[Any, ...]] = []
    flag_rows: list[tuple[Any, ...]] = []
    nationality: list[tuple[Any, ...]] = []
    finding_values = is_finding.to_numpy(copy=False)
    duplicate_groups: dict[str, str] = {}
    for pos, (idx, row) in enumerate(frame.iterrows()):
        f = flags.iloc[pos]
        duplicate = bool(f["DUP"])
        if duplicate:
            dup_key = [row[k].date() if k == "FLT_DATE" and pd.notna(row[k]) else row[k] for k in KEY]
            key_json = as_json(dup_key)
            group = duplicate_groups.get(key_json)
            if group is None:
                group = hashlib.sha256(key_json.encode()).hexdigest()
                duplicate_groups[key_json] = group
        else:
            group = None
        values: tuple[Any, ...] = (
            run_id, pos + 1, text(row.get("id")), text(row.get("ref_id")),
            text(row.get("airlines_id")), text(row.get("FLT_NUMBER")),
            None if pd.isna(row["FLT_DATE"]) else row["FLT_DATE"].date(),
            text(row.get("ORI")), text(row.get("DEST")), bool(f["LENGKAP"]),
            f["ISI"], duplicate, bool(finding_values[pos]), group,
        )
        if include_source:
            source_record = {k: v for k, v in row.items() if not k.endswith("_N")}
            if idx in submitted_codes:
                source_record["airlines_id"] = submitted_codes[idx]  # preserve submitted casing/spacing
            values += (as_json(source_record),)
        flights.append((*values, as_json(display[pos])))
        if include_detail_tables:
            flag_rows.extend((run_id, pos + 1, code) for code, val in f.items()
                             if code.startswith(("MISS_", "FORMAT_", "WARN_")) and bool(val))

    if include_detail_tables:
        entries: dict[int, int] = {}
        for row in nat.itertuples(index=False):
            pos = positions[row.idx]
            entries[pos] = entries.get(pos, 0) + 1
            nationality.append((
                run_id, pos, entries[pos], text(row.raw), text(row.pax_raw),
                None, clean(row.pax), bool(row.spec_ok), bool(row.pax_present),
                bool(row.pax_notnum), bool(row.pax_negatif),
            ))

    # Pack global, scorecard, daily, and daily_by_airline scopes into summaries tuples.
    summaries: list[tuple[Any, ...]] = [(run_id, "global", "global", None, None, as_json({
        k: report[k] for k in ("kpis", "metrics", "findings_total_by_airline")
    }))]
    for key, scope in (("scorecard", "airline"), ("daily", "day"), ("daily_by_airline", "day_airline")):
        for row in report[key]:
            airline = str(row["airline"]) if scope != "day" else None
            day = row["tanggal"] if scope != "airline" else None
            suffix = ":".join(str(v) for v in (day, airline) if v is not None)
            summaries.append((run_id, f"{scope}:{suffix}", scope, airline, day, as_json(row)))
    return flights, nationality, flag_rows, summaries


# Function to atomically replace prior month data and publish a completed run, because readers expect all-or-nothing snapshots
def publish(
    conn: Any,
    run_id: str,
    checked: CheckedRows,
    report: dict[str, Any],
    *,
    include_source: bool = True,
    include_detail_tables: bool = True,
    restore_published_at: object = None,
) -> None:
    # Replace the whole month in one commit so readers never observe partial rows.
    assert_lock(conn)
    try:
        current = execute(conn, "SELECT status, period_month FROM runs WHERE run_id=%s FOR UPDATE", (run_id,))
        if not current or current[0][0] != "running":
            raise ValueError("Run tidak ada atau sudah selesai; tidak boleh ditulis ulang.")
        month = current[0][1]
        validate_month(checked.frame, month)
        groups = payloads(checked, report, run_id, include_source=include_source, include_detail_tables=include_detail_tables)

        flight_cols = (
            "run_id,row_no,source_id,source_ref_id,airline_code,flight_number,flight_date,"
            "origin_code,destination_code,is_complete,content_label,is_duplicate,is_finding,"
            "duplicate_group" + (",record_payload" if include_source else "") + ",row_result"
        )
        flight_sql = f"INSERT INTO flights ({flight_cols}) VALUES ({','.join(['%s'] * len(flight_cols.split(',')))})"
        summary_sql = "INSERT INTO summaries (run_id,summary_key,scope,airline_code,summary_date,payload) VALUES (%s,%s,%s,%s,%s,%s)"
        targets: tuple[tuple[str, str, list[tuple[Any, ...]]], ...]
        if include_detail_tables:
            delete_tables: tuple[str, ...] = ("flags", "nationality_entries", "flights", "summaries")
            targets = (
                ("flights", flight_sql, groups[0]),
                ("nationality_entries", "INSERT INTO nationality_entries (run_id,row_no,entry_no,raw_code,raw_pax,mapped_code,pax_value,spec_ok,pax_present,pax_notnum,pax_negative) VALUES (" + ",".join(["%s"] * 11) + ")", groups[1]),
                ("flags", "INSERT INTO flags (run_id,row_no,flag_code) VALUES (%s,%s,%s)", groups[2]),
                ("summaries", summary_sql, groups[3]),
            )
        else:
            delete_tables = ("flights", "summaries")
            targets = (("flights", flight_sql, groups[0]), ("summaries", summary_sql, groups[3]))

        invalid = execute(
            conn,
            "SELECT r.run_id FROM runs r JOIN runs owner ON owner.run_id=r.result_run_id "
            "WHERE (r.period_month=%s OR owner.period_month=%s) AND r.period_month<>owner.period_month LIMIT 1",
            (month, month),
        )
        if invalid:
            raise ValueError("Rujukan pemilik hasil lintas bulan tidak sah.")

        # Purge prior run payloads for this month and mark superseded rows before inserting new batches.
        old_ids = [row[0] for row in execute(
            conn, "SELECT run_id FROM runs WHERE period_month=%s AND run_id<>%s ORDER BY run_id", (month, run_id)
        )]
        tables_to_delete = delete_tables
        if old_ids and not include_detail_tables:
            existing_tables = {
                (row[0].decode("ascii") if isinstance(row[0], (bytes, bytearray)) else str(row[0])).lower()
                for row in execute(conn, "SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE()")
            }
            legacy_prefix = tuple(name for name in ("flags", "nationality_entries") if name in existing_tables)
            if legacy_prefix:
                tables_to_delete = legacy_prefix + delete_tables
        for table in tables_to_delete:
            for offset in range(0, len(old_ids), 250):
                batch = tuple(old_ids[offset:offset + 250])
                execute(conn, f"DELETE FROM {table} WHERE run_id IN ({','.join(['%s'] * len(batch))})", batch)
        execute(
            conn,
            "UPDATE runs SET payload_deleted_at=COALESCE(payload_deleted_at,UTC_TIMESTAMP(6)) "
            "WHERE period_month=%s AND run_id<>%s AND status IN ('published','superseded')",
            (month, run_id),
        )

        # Insert new rows in batches and verify exact row counts before marking the run published.
        for _table, sql, records in targets:
            for offset in range(0, len(records), 250):
                execute(conn, sql, records[offset:offset + 250], many=True)
        for table, _sql, records in targets:
            if execute(conn, f"SELECT COUNT(*) FROM {table} WHERE run_id=%s", (run_id,))[0][0] != len(records):
                raise ValueError("Rekonsiliasi jumlah hasil gagal.")

        execute(conn, "UPDATE runs SET status='superseded' WHERE period_month=%s AND status='published'", (month,))
        if restore_published_at is not None and not isinstance(restore_published_at, datetime):
            raise TypeError("Waktu publikasi yang dipulihkan harus berasal dari metadata DATETIME.")
        clock = "UTC_TIMESTAMP(6)" if restore_published_at is None else "%s"
        times: tuple[Any, ...] = () if restore_published_at is None else (restore_published_at, restore_published_at)
        execute(
            conn,
            f"UPDATE runs SET status='published', phase='Selesai', progress_pct=100, "
            f"finished_at={clock}, published_at={clock}, record_count=%s, source_stamp=%s "
            f"WHERE run_id=%s AND status='running'",
            (*times, len(checked.frame), report["sumber_stempel"], run_id),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
