"""Run lifecycle and atomic publication. Caller owns the connection and lock."""

import hashlib
import json
import math
from contextlib import contextmanager
from datetime import date, datetime
from uuid import UUID, uuid4

import pandas as pd

import config
from domain.labels import KEY
from etl_trace import action, span


class WorkerBusy(RuntimeError):
    pass


class RunIdConflict(RuntimeError):
    """A caller-supplied run ID already belongs to a different month."""


class RunAlreadyExists(RuntimeError):
    def __init__(self, run):
        self.run = run
        super().__init__(f"Run {run['run_id']} already exists with status {run['status']}.")


def execute(conn, sql, params=(), many=False):
    with conn.cursor() as cur:
        if many:
            if params:
                cur.executemany(sql, params)
        else:
            cur.execute(sql, params)
        return cur.fetchall() if cur.with_rows else []


def lock_name(conn):
    database = execute(conn, "SELECT DATABASE()")[0][0]
    return "airline-worker:" + hashlib.sha256(database.encode()).hexdigest()[:48]


def assert_lock(conn):
    held = execute(conn, "SELECT IS_USED_LOCK(%s) = CONNECTION_ID()", (lock_name(conn),))[0][0]
    if held != 1:
        raise RuntimeError("Koneksi ini tidak memegang pengunci worker.")


@contextmanager
def worker_lock(conn):
    name = lock_name(conn)
    if execute(conn, "SELECT GET_LOCK(%s, 0)", (name,))[0][0] != 1:
        raise WorkerBusy("Worker lain masih berjalan; coba lagi setelah selesai.")
    try:
        yield
    finally:
        # Never reconnect: losing the session also loses its authority to publish.
        try:
            conn.rollback()
            execute(conn, "SELECT RELEASE_LOCK(%s)", (name,))
        except Exception:
            pass  # The owner must close the connection even after a network failure.


@action("db.write.recover_interrupted")
def recover_interrupted(conn):
    with span("db.write.recover_interrupted.assert_lock"):
        assert_lock(conn)
    with span("db.write.recover_interrupted.execute"):
        execute(conn, """UPDATE runs SET status='failed', finished_at=UTC_TIMESTAMP(6),
            phase='Terputus', error_message='Worker sebelumnya terputus sebelum publikasi.'
            WHERE status='running'""")
    with span("db.write.recover_interrupted.conn_commit"):
        conn.commit()


@action("db.write.get_run")
def get_run(conn, run_id):
    """Return one run's durable control state without reading passenger data."""
    try:
        canonical_id = str(UUID(str(run_id)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("run_id must be a valid UUID.") from exc
    with span("db.write.get_run.execute"):
        rows = execute(conn, """SELECT run_id, period_month, source, status, phase,
            progress_pct, error_message FROM runs WHERE run_id=%s""", (canonical_id,))
    if not rows:
        return None
    row = rows[0]
    return {
        "run_id": row[0],
        "month": row[1].strftime("%Y-%m"),
        "source": row[2],
        "status": row[3],
        "phase": row[4],
        "pct": int(row[5]),
        "error": row[6],
    }


@action("db.write.start_run")
def start_run(conn, month, source, run_id=None):
    with span("db.write.start_run.assert_lock"):
        assert_lock(conn)
    with span("db.write.start_run.check_not_isinstance_month_date_or_month_day_1"):
        if not isinstance(month, date) or month.day != 1:
            raise ValueError("Bulan harus berupa tanggal pertama bulan.")
    with span("db.write.start_run.run_id"):
        try:
            run_id = str(UUID(str(run_id))) if run_id is not None else str(uuid4())
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError("run_id must be a valid UUID.") from exc
    with span("db.write.start_run.execute"):
        execute(conn, """INSERT INTO runs
            (run_id, period_month, source, status, started_at, schema_version)
            VALUES (%s,%s,%s,'running',UTC_TIMESTAMP(6),%s)""",
            (run_id, month, source, config.SCHEMA_VERSI))
    with span("db.write.start_run.conn_commit"):
        conn.commit()
    return run_id


@action("db.write.progress")
def progress(conn, run_id, phase, pct):
    with span("db.write.progress.assert_lock"):
        assert_lock(conn)
    with span("db.write.progress.execute"):
        execute(conn, """UPDATE runs SET phase=%s, progress_pct=%s
            WHERE run_id=%s AND status='running'""", (phase, pct, run_id))
    with span("db.write.progress.conn_commit"):
        conn.commit()


@action("db.write.fail_run")
def fail_run(conn, run_id, message):
    with span("db.write.fail_run.conn_rollback"):
        conn.rollback()
    with span("db.write.fail_run.assert_lock"):
        assert_lock(conn)
    with span("db.write.fail_run.execute"):
        execute(conn, """UPDATE runs SET status='failed', finished_at=UTC_TIMESTAMP(6),
            phase='Gagal', error_message=%s WHERE run_id=%s AND status='running'""",
            (message, run_id))
    with span("db.write.fail_run.conn_commit"):
        conn.commit()


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "item"):
        return clean(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def as_json(value):
    return json.dumps(clean(value), ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def text(value):
    value = clean(value)
    return None if value is None else str(value)


@action("db.write.validate_month")
def validate_month(frame, month):
    with span("db.write.validate_month.check_frame_empty"):
        if frame.empty:
            raise ValueError("Sumber kosong: hasil lama dipertahankan; kebijakan data kosong belum ditetapkan.")
    with span("db.write.validate_month.dates"):
        dates = frame["FLT_DATE"].dropna()
    with span("db.write.validate_month.check_dates_empty"):
        if dates.empty:
            raise ValueError("Tidak ada tanggal terbaca untuk memverifikasi bulan sumber.")
    with span("db.write.validate_month.check__dates_dt_year_month_year_dates_dt_month_month_month_a"):
        if ((dates.dt.year != month.year) | (dates.dt.month != month.month)).any():
            raise ValueError("Sumber memuat tanggal di luar bulan yang diminta.")


@action("db.write.payloads")
def payloads(checked, report, run_id):
    """Associate display rows by stable input index, never by source ID."""
    with span("db.write.payloads.frame_flags_nat"):
        frame, flags, nat = checked.frame, checked.flags, checked.nationalities
    with span("db.write.payloads.check_not_frame_index_equals_flags_index_or_not_frame_index_"):
        if not frame.index.equals(flags.index) or not frame.index.is_unique:
            raise ValueError("Indeks rekaman dan flag tidak sejajar.")
    with span("db.write.payloads.is_finding"):
        is_finding = ~flags["LENGKAP"] | flags["ISI"].ne("Valid") | flags["DUP"]
    with span("db.write.payloads.display"):
        display = {}
    with span("db.write.payloads.loop__mask_name"):
        for mask, name in ((is_finding, "findings"), (~is_finding, "valid_rows")):
            indices = frame.loc[mask].sort_values(["FLT_DATE", "id"], kind="mergesort").index
            if len(indices) != len(report[name]):
                raise ValueError("Jumlah rincian laporan tidak cocok dengan rekaman.")
            display.update(zip(indices, report[name]))
    with span("db.write.payloads.check_report_kpis_total_len_frame_or_report_kpis_total_findi"):
        if report["kpis"]["total"] != len(frame) or report["kpis"]["total_findings"] != int(is_finding.sum()):
            raise ValueError("Jumlah ringkasan tidak cocok dengan rekaman.")
    with span("db.write.payloads.positions"):
        positions = {idx: pos for pos, idx in enumerate(frame.index, 1)}
    with span("db.write.payloads.flights_flag_rows_nationality"):
        flights, flag_rows, nationality = [], [], []
    with span("db.write.payloads.loop__idx_row"):
        for idx, row in frame.iterrows():
            f = flags.loc[idx]
            duplicate = bool(f["DUP"])
            duplicate_key = [row[k].date() if k == "FLT_DATE" and pd.notna(row[k]) else row[k] for k in KEY]
            group = hashlib.sha256(as_json(duplicate_key).encode()).hexdigest() if duplicate else None
            flights.append((run_id, positions[idx], text(row.get("id")), text(row.get("ref_id")),
                text(row.get("airlines_id")), text(row.get("FLT_NUMBER")),
                None if pd.isna(row["FLT_DATE"]) else row["FLT_DATE"].date(),
                text(row.get("ORI")), text(row.get("DEST")), bool(f["LENGKAP"]),
                f["ISI"], duplicate, bool(is_finding.at[idx]), group,
                as_json({k: v for k, v in row.items() if not k.endswith("_N")}), as_json(display[idx])))
            flag_rows.extend((run_id, positions[idx], code) for code, value in f.items()
                             if code.startswith(("MISS_", "FORMAT_", "WARN_")) and bool(value))
    with span("db.write.payloads.entries"):
        entries = {}
    with span("db.write.payloads.loop_row"):
        for row in nat.itertuples(index=False):
            pos = positions[row.idx]
            entries[pos] = entries.get(pos, 0) + 1
            nationality.append((run_id, pos, entries[pos], text(row.raw), text(row.pax_raw),
                clean(row.mapped), clean(row.pax), bool(row.spec_ok), bool(row.pax_present),
                bool(row.pax_notnum), bool(row.pax_negatif)))
    with span("db.write.payloads.summaries"):
        summaries = [(run_id, "global", "global", None, None, as_json({
            k: report[k] for k in ("kpis", "metrics", "insights", "findings_total_by_airline")}))]
    with span("db.write.payloads.loop__key_scope"):
        for key, scope in (("scorecard", "airline"), ("daily", "day"), ("daily_by_airline", "day_airline")):
            for row in report[key]:
                airline = str(row["airline"]) if scope != "day" else None
                day = row["tanggal"] if scope != "airline" else None
                suffix = ":".join(str(v) for v in (day, airline) if v is not None)
                summaries.append((run_id, f"{scope}:{suffix}", scope, airline, day, as_json(row)))
    return flights, nationality, flag_rows, summaries


@action("db.write.publish")
def publish(conn, run_id, checked, report):
    """All children and public-version switch commit together; failures roll back."""
    with span("db.write.publish.assert_lock"):
        assert_lock(conn)
    try:
        current = execute(conn, "SELECT status, period_month FROM runs WHERE run_id=%s FOR UPDATE", (run_id,))
        if not current or current[0][0] != "running":
            raise ValueError("Run tidak ada atau sudah selesai; tidak boleh ditulis ulang.")
        month = current[0][1]
        validate_month(checked.frame, month)
        groups = payloads(checked, report, run_id)
        sqls = (
            "INSERT INTO flights (run_id,row_no,source_id,source_ref_id,airline_code,flight_number,flight_date,origin_code,destination_code,is_complete,content_label,is_duplicate,is_finding,duplicate_group,record_payload,row_result) VALUES (" + ",".join(["%s"] * 16) + ")",
            "INSERT INTO nationality_entries (run_id,row_no,entry_no,raw_code,raw_pax,mapped_code,pax_value,spec_ok,pax_present,pax_notnum,pax_negative) VALUES (" + ",".join(["%s"] * 11) + ")",
            "INSERT INTO flags (run_id,row_no,flag_code) VALUES (%s,%s,%s)",
            "INSERT INTO summaries (run_id,summary_key,scope,airline_code,summary_date,payload) VALUES (%s,%s,%s,%s,%s,%s)",
        )
        for sql, records in zip(sqls, groups):
            for offset in range(0, len(records), 250):
                execute(conn, sql, records[offset:offset + 250], many=True)
        for table, records in zip(("flights", "nationality_entries", "flags", "summaries"), groups):
            if execute(conn, f"SELECT COUNT(*) FROM {table} WHERE run_id=%s", (run_id,))[0][0] != len(records):
                raise ValueError("Rekonsiliasi jumlah hasil gagal.")
        execute(conn, "UPDATE runs SET status='superseded' WHERE period_month=%s AND status='published'", (month,))
        execute(conn, """UPDATE runs SET status='published', phase='Selesai', progress_pct=100,
            finished_at=UTC_TIMESTAMP(6), published_at=UTC_TIMESTAMP(6), record_count=%s,
            source_stamp=%s WHERE run_id=%s AND status='running'""",
            (len(checked.frame), report["sumber_stempel"], run_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
