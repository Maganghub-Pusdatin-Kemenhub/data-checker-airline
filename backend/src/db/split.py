"""Durable handoff between the examination and dashboard MySQL instances."""

import gzip
import hashlib
import json
import logging
from contextlib import closing
from uuid import UUID

import mysql.connector

import config
from db import connection, write
from etl_trace import TimedConnection, action, current, span

execute = write.execute
logger = logging.getLogger(__name__)
FLIGHT_COLUMNS = ("run_id,row_no,source_id,source_ref_id,airline_code,flight_number,"
                  "flight_date,origin_code,destination_code,is_complete,content_label,"
                  "is_duplicate,is_finding,duplicate_group,record_payload,row_result")
NATIONALITY_COLUMNS = ("run_id,row_no,entry_no,raw_code,raw_pax,mapped_code,pax_value,"
                       "spec_ok,pax_present,pax_notnum,pax_negative")
SUMMARY_COLUMNS = "run_id,summary_key,scope,airline_code,summary_date,payload"
RUN_COLUMNS = ("run_id,period_month,source,status,started_at,finished_at,published_at,"
               "phase,progress_pct,error_message,schema_version,input_digest,processing_digest,"
               "result_run_id,payload_deleted_at,source_stamp,record_count")
SOURCE_TABLES = ("flags", "nationality_entries", "flights", "summaries")
READ_TABLES = ("flight_details", "flight_list", "duplicate_groups", "summaries")


def connect(role):
    conn = connection.connect(role)
    return TimedConnection(conn) if current() else conn


def batches(records, size=250):
    batch = []
    for record in records:
        batch.append(record)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def insert(conn, table, columns, records):
    placeholders = ",".join(["%s"] * len(columns.split(",")))
    sql = f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"
    count = 0
    with span(f"db.split.insert.{table}") as info:
        for batch in batches(records):
            execute(conn, sql, batch, many=True)
            count += len(batch)
        info["rows"] = count
    return count


def replace_month(conn, tables, month, run_id):
    invalid = execute(conn, """SELECT 1 FROM runs r JOIN runs o ON o.run_id=r.result_run_id
        WHERE (r.period_month=%s OR o.period_month=%s) AND r.period_month<>o.period_month
        LIMIT 1""", (month, month))
    if invalid:
        raise ValueError("Rujukan pemilik hasil lintas bulan tidak sah.")
    old = execute(conn, "SELECT run_id FROM runs WHERE period_month=%s AND run_id<>%s",
                  (month, run_id))
    for table in tables:
        for batch in batches(row[0] for row in old):
            placeholders = ",".join(["%s"] * len(batch))
            execute(conn, f"DELETE FROM {table} WHERE run_id IN ({placeholders})", tuple(batch))
    execute(conn, """UPDATE runs SET payload_deleted_at=COALESCE(payload_deleted_at,UTC_TIMESTAMP(6))
        WHERE period_month=%s AND run_id<>%s AND status IN ('published','superseded')""",
        (month, run_id))
    execute(conn, "UPDATE runs SET status='superseded' WHERE period_month=%s AND status='published'",
            (month,))


def verify_count(conn, table, run_id, count):
    if execute(conn, f"SELECT COUNT(*) FROM {table} WHERE run_id=%s", (run_id,))[0][0] != count:
        raise ValueError(f"Jumlah baris {table} tidak cocok.")


def archive(value):
    # Version 1 is gzip-compressed UTF-8 JSON. Keep the marker outside the gzip member.
    return b"\x01" + gzip.compress(value.encode("utf-8"), compresslevel=1, mtime=0)


def unarchive(value):
    if not value.startswith(b"\x01"):
        raise ValueError("Format hasil terkompresi tidak dikenal.")
    return json.loads(gzip.decompress(value[1:]))


def hash_records(digest, name, records):
    digest.update(name.encode() + b"\n")
    for record in records:
        encoded = write.as_json(record).encode()
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)


@action("db.split.prepare")
def prepare(conn, run_id, checked, report):
    write.assert_lock(conn)
    flights, nationality, flags, summaries = write.payloads(checked, report, run_id)
    try:
        with span("db.split.compress"):
            flights = [(*row[:-1], archive(row[-1])) for row in flights]
        for table, columns, records in (
            ("flights", FLIGHT_COLUMNS, flights),
            ("nationality_entries", NATIONALITY_COLUMNS, nationality),
            ("flags", "run_id,row_no,flag_code", flags),
            ("summaries", SUMMARY_COLUMNS, summaries),
        ):
            insert(conn, table, columns, records)
            verify_count(conn, table, run_id, len(records))
        execute(conn, """UPDATE runs SET publication_state='ready', source_stamp=%s,
            record_count=%s, phase='Menunggu publikasi', progress_pct=95
            WHERE run_id=%s AND status='running' AND publication_state='none'""",
            (report["sumber_stempel"], len(flights), run_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def projection(source, run_id, record_count):
    rows = execute(source, """SELECT row_no,airline_code,flight_date,is_complete,content_label,
        is_duplicate,is_finding,duplicate_group,row_result FROM flights WHERE run_id=%s
        ORDER BY flight_date IS NULL, flight_date, source_id IS NULL, source_id, row_no""",
        (run_id,))
    summary = execute(source, """SELECT summary_key,scope,airline_code,summary_date,payload
        FROM summaries WHERE run_id=%s ORDER BY summary_key""", (run_id,))
    groups, flights, details = {}, [], []
    digest = hashlib.sha256()
    for rank, row in enumerate(rows, 1):
        number, airline, day, complete, label, duplicate, finding, group, packed = row
        payload = unarchive(packed)
        if "teknis" in payload:
            details.append((number, write.as_json(payload.pop("teknis"))))
        dup = payload.get("dup")
        group_id = None
        if isinstance(dup, dict) and "anggota" in dup:
            group_id = bytes.fromhex(group)
            members = write.as_json(dup.pop("anggota"))
            if groups.setdefault(group_id, members) != members:
                # Some legacy rows may carry different member lists for the same group.
                # Preserve their payload rather than silently substituting another list.
                group_id = hashlib.sha256(group_id + members.encode()).digest()
                if groups.setdefault(group_id, members) != members:
                    raise ValueError("Identitas kelompok duplikat bertabrakan.")
        flights.append((number, rank, airline, day, complete, label, duplicate, finding,
                        group_id.hex() if group_id is not None else None, write.as_json(payload)))
    global_rows = [json.loads(row[4]) for row in summary if row[1] == "global"]
    if len(rows) != record_count or len(global_rows) != 1:
        raise ValueError("Hasil penerbangan dan ringkasan tidak lengkap.")
    kpis = global_rows[0]["kpis"]
    if kpis["total"] != record_count or kpis["total_findings"] != sum(row[6] for row in rows):
        raise ValueError("Jumlah ringkasan tidak cocok dengan daftar.")
    group_rows = [(key.hex(), groups[key]) for key in sorted(groups)]
    for name, records in (("groups", group_rows), ("list", flights), ("details", details),
                          ("summaries", summary)):
        hash_records(digest, name, records)
    return group_rows, flights, details, summary, digest.digest()


def run_metadata(source, run_id):
    return execute(source, f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id=%s", (run_id,))[0]


def mirror(source, run_id):
    """Status is advisory; the dashboard's publication commit owns public visibility."""
    row = run_metadata(source, run_id)
    if row[3] in ("published", "superseded"):
        return
    try:
        with closing(connect("publisher")) as dashboard:
            execute(dashboard, """INSERT INTO runs
                (run_id,period_month,source,status,started_at,finished_at,phase,progress_pct,
                 error_message,schema_version,status_updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(6)) AS incoming
                ON DUPLICATE KEY UPDATE
                finished_at=IF(runs.status='running',incoming.finished_at,runs.finished_at),
                phase=IF(runs.status='running',incoming.phase,runs.phase),
                progress_pct=IF(runs.status='running',incoming.progress_pct,runs.progress_pct),
                error_message=IF(runs.status='running',incoming.error_message,runs.error_message),
                status_updated_at=IF(runs.status='running',incoming.status_updated_at,runs.status_updated_at),
                status=IF(runs.status='running',incoming.status,runs.status)""",
                (*row[:6], *row[7:11]))
            dashboard.commit()
    except (mysql.connector.Error, connection.DatabaseConfigurationError) as exc:
        logger.warning("Pembaruan status dashboard tertunda (%s).", type(exc).__name__)


def insert_projection(dashboard, run_id, groups, flights, details, summaries):
    tables = (
        ("duplicate_groups", "run_id,group_id,members",
         ((run_id, bytes.fromhex(key), value) for key, value in groups)),
        ("flight_list", "run_id,row_no,sort_order,airline_code,flight_date,is_complete,"
         "content_label,is_duplicate,is_finding,group_id,list_payload",
         ((run_id, *r[:8], bytes.fromhex(r[8]) if r[8] else None, r[9]) for r in flights)),
        ("flight_details", "run_id,row_no,technical", ((run_id, *r) for r in details)),
        ("summaries", SUMMARY_COLUMNS, ((run_id, *r) for r in summaries)),
    )
    for (table, columns, records), expected in zip(tables, (groups, flights, details, summaries)):
        insert(dashboard, table, columns, records)
        verify_count(dashboard, table, run_id, len(expected))


@action("db.split.deliver")
def deliver(source, run_id):
    write.assert_lock(source)
    metadata = run_metadata(source, run_id)
    month = metadata[1]
    with span("db.split.project"):
        groups, flights, details, summaries, digest = projection(source, run_id, metadata[-1])
    with closing(connect("publisher")) as dashboard, write.worker_lock(dashboard):
        stored = execute(dashboard, """SELECT period_month,status,publication_digest,published_at
            FROM runs WHERE run_id=%s FOR UPDATE""", (run_id,))
        if stored and stored[0][0] != month:
            raise write.RunIdConflict("run_id sudah dipakai untuk bulan lain.")
        if stored and stored[0][1] == "published":
            if stored[0][2] != digest:
                raise ValueError("Manifest publikasi berbeda.")
        else:
            if stored and stored[0][1] != "running":
                raise ValueError("Versi dashboard sudah ditutup.")
            if not stored:
                execute(dashboard, """INSERT INTO runs
                    (run_id,period_month,source,status,started_at,schema_version)
                    VALUES (%s,%s,%s,'running',%s,%s)""",
                    (run_id, month, metadata[2], metadata[4], metadata[10]))
            with span("db.split.dashboard.replace"):
                replace_month(dashboard, READ_TABLES, month, run_id)
            insert_projection(dashboard, run_id, groups, flights, details, summaries)
            write.assert_lock(source)
            execute(dashboard, """UPDATE runs SET status='published',phase='Selesai',progress_pct=100,
                finished_at=UTC_TIMESTAMP(6),published_at=UTC_TIMESTAMP(6),status_updated_at=UTC_TIMESTAMP(6),
                record_count=%s,source_stamp=%s,publication_digest=%s WHERE run_id=%s""",
                (metadata[-1], metadata[-2], digest, run_id))
            with span("db.split.dashboard.commit"):
                dashboard.commit()
        published_at = execute(dashboard, "SELECT published_at FROM runs WHERE run_id=%s",
                               (run_id,))[0][0]
        # A commit acknowledgement can be lost. The next attempt reconciles the
        # immutable dashboard digest before touching the examination payload.
        with span("db.split.check.finalize"):
            write.assert_lock(source)
            replace_month(source, SOURCE_TABLES, month, run_id)
            execute(source, """UPDATE runs SET status='published',publication_state='published',
                phase='Selesai',progress_pct=100,finished_at=%s,published_at=%s,publication_digest=%s
                WHERE run_id=%s AND publication_state='ready'""",
                (published_at, published_at, digest, run_id))
            source.commit()


def reconcile_abandoned(conn):
    write.assert_lock(conn)
    rows = execute(conn, """SELECT run_id FROM runs WHERE status='running'
        AND publication_state='none'""")
    execute(conn, """UPDATE runs SET status='failed',finished_at=UTC_TIMESTAMP(6),
        phase='Terputus',error_message='Worker sebelumnya terputus sebelum publikasi.'
        WHERE status='running' AND publication_state='none'""")
    conn.commit()
    for (run_id,) in rows:
        mirror(conn, run_id)


def begin(conn, requested_id, month, source):
    """Resolve an interrupted handoff before starting any newer work."""
    rows = execute(conn, """SELECT run_id,period_month FROM runs
        WHERE publication_state='ready' ORDER BY started_at,run_id""")
    for pending, pending_month in rows:
        if pending == requested_id and pending_month != month:
            raise write.RunIdConflict("run_id sudah dipakai untuk bulan lain.")
        deliver(conn, pending)
    reconcile_abandoned(conn)
    existing = execute(conn, "SELECT period_month,status FROM runs WHERE run_id=%s", (requested_id,))
    if existing:
        if existing[0][0] != month:
            raise write.RunIdConflict("run_id sudah dipakai untuk bulan lain.")
        raise write.RunAlreadyExists({"run_id": str(UUID(bytes=requested_id)), "status": existing[0][1]})
    execute(conn, """INSERT INTO runs (run_id,period_month,source,status,started_at,schema_version)
        VALUES (%s,%s,%s,'running',UTC_TIMESTAMP(6),%s)""",
        (requested_id, month, source, config.SCHEMA_VERSI))
    conn.commit()
    mirror(conn, requested_id)


def progress(conn, run_id, phase, pct):
    write.progress(conn, run_id, phase, pct)
    mirror(conn, run_id)


def fail(conn, run_id, error):
    conn.rollback()
    if execute(conn, "SELECT publication_state FROM runs WHERE run_id=%s", (run_id,)) == [("none",)]:
        write.fail_run(conn, run_id, error)
    mirror(conn, run_id)
