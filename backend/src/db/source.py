"""Durable raw-source ingestion on the source MySQL database only."""

import hashlib
import json
import logging
from datetime import date, datetime
from uuid import UUID

import mysql.connector
from db import connection, write
from etl_trace import TimedConnection, action, current
from ingest import file_loader

RUN_COLUMNS = ("run_id,period_month,source,status,started_at,finished_at,record_count,error_message,ingest_sequence,"
               "payload_deleted_at,replaced_by_run_id,delivered_at,legacy_metadata,delivery_metadata")
RUN_METADATA_COLUMNS = ("run_id", "period_month", "source", "status", "started_at", "finished_at", "published_at",
                        "phase", "progress_pct", "error_message", "schema_version", "input_digest",
                        "processing_digest", "result_run_id", "payload_deleted_at", "source_stamp", "record_count")
INSERT_BATCH_SIZE = 250
logger = logging.getLogger(__name__)


class RunIdConflict(RuntimeError):
    """A run ID is already assigned to another month or source."""


class RunAlreadyExists(RuntimeError):
    def __init__(self, run):
        self.run = run
        super().__init__(f"Source run {run['run_id']} already exists with status {run['status']}.")


class SourceIntegrityError(RuntimeError):
    """The source registry and its immutable records do not agree."""


class RunNotCompleted(LookupError):
    """Raw records are available only after the completed marker commits."""


def encode_run_metadata(values):
    if len(values) != len(RUN_METADATA_COLUMNS):
        raise SourceIntegrityError("Jumlah kolom metadata run tidak cocok.")
    result = {}
    for key, value in zip(RUN_METADATA_COLUMNS, values):
        if isinstance(value, (date, datetime)):
            value = value.isoformat()
        elif isinstance(value, (bytes, bytearray)):
            value = bytes(value).hex()
        result[key] = value
    return result


def decode_run_metadata(value):
    if value is None:
        return None
    if isinstance(value, (str, bytes, bytearray)):
        value = json.loads(value)
    if not isinstance(value, dict) or set(value) != set(RUN_METADATA_COLUMNS):
        raise SourceIntegrityError("Bentuk metadata publikasi tidak cocok.")
    return value


def restore_run_metadata(value):
    packed = decode_run_metadata(value)
    if packed is None:
        raise SourceIntegrityError("Metadata run untuk pemulihan tidak tersedia.")
    result = []
    for key in RUN_METADATA_COLUMNS:
        item = packed[key]
        if item is not None:
            if key == "period_month":
                item = date.fromisoformat(item)
            elif key in {"started_at", "finished_at", "published_at", "payload_deleted_at"}:
                item = datetime.fromisoformat(item)
            elif key in {"input_digest", "processing_digest"}:
                item = bytes.fromhex(item)
        result.append(item)
    return tuple(result)


def decode_legacy_metadata(value):
    if value is None:
        return None
    if isinstance(value, (str, bytes, bytearray)):
        try:
            value = json.loads(value)
        except (ValueError, TypeError) as exc:
            raise SourceIntegrityError("Metadata migrasi sumber tidak terbaca.") from exc
    if (not isinstance(value, dict) or value.get("format") != "cqrs-legacy-source-v1"
            or not isinstance(value.get("run"), dict) or "payload_owner_run_id" not in value):
        raise SourceIntegrityError("Format metadata migrasi sumber tidak dikenal.")
    return value


def payload_owner(metadata, lookup):
    """Resolve an explicit legacy owner, never substitute an unrelated run."""
    if metadata["status"] != "completed" or metadata.get("payload_deleted_at") is not None:
        raise RunNotCompleted("Payload sumber tidak tersedia pada versi ini.")
    legacy = metadata.get("legacy_metadata")
    owner_id = legacy["payload_owner_run_id"] if legacy is not None else metadata["run_id"]
    if owner_id == metadata["run_id"]:
        return owner_id
    owner = lookup(owner_id)
    if (owner is None or owner["month"] != metadata["month"] or owner["status"] != "completed"
            or owner.get("payload_deleted_at") is not None
            or owner["record_count"] != metadata["record_count"]):
        raise SourceIntegrityError("Rujukan pemilik sumber tidak sah.")
    parent = owner.get("legacy_metadata")
    if parent is not None and parent["payload_owner_run_id"] != owner_id:
        raise SourceIntegrityError("Rantai pemilik sumber tidak diperbolehkan.")
    return owner_id


def reconcile_deliveries(connect=None, *, stop_event=None):
    """Ingest-owned acknowledgement and original same-month payload retention.

    The builder has no DB1 write credentials. This operation runs independently
    in ingest control, and contacts DB2 before opening any DB1 transaction.
    """
    connector = connection.connect if connect is None else connect
    dashboard = connector("read")
    try:
        fields = ",".join("r." + name for name in RUN_METADATA_COLUMNS)
        acknowledgements = write.execute(dashboard, f"""SELECT {fields},c.source_sequence
            FROM runs r JOIN builder_checkpoints c ON c.run_id=r.run_id
            WHERE r.status IN ('published','superseded','failed')
            ORDER BY c.source_sequence""")
    finally:
        dashboard.close()
    if stop_event is not None and stop_event.is_set():
        return {"stopped": True, "acknowledged": 0, "retired": 0}
    if not acknowledgements:
        return {"acknowledged": 0, "retired": 0}
    source_db = connector("source")
    lock = None
    held = False
    try:
        name = write.execute(source_db, "SELECT DATABASE()")[0][0]
        lock = "airline-source-retention:" + hashlib.sha256(name.encode()).hexdigest()[:36]
        if write.execute(source_db, "SELECT GET_LOCK(%s,0)", (lock,))[0][0] != 1:
            return {"busy": True, "acknowledged": 0, "retired": 0}
        held = True
        acknowledged = retired = 0
        for acknowledgement in acknowledgements:
            if stop_event is not None and stop_event.is_set():
                source_db.rollback()
                return {"stopped": True, "acknowledged": 0, "retired": 0}
            result_values, sequence = acknowledgement[:-1], acknowledgement[-1]
            packed = encode_run_metadata(result_values)
            identity, month, status = result_values[0], result_values[1], result_values[3]
            published_at, count = result_values[6], result_values[-1]
            row = _registry_row(source_db, identity)
            meta = _metadata(row)
            expected_count = (meta["legacy_metadata"]["run"]["record_count"]
                              if meta and meta["legacy_metadata"] is not None else meta["record_count"] if meta else None)
            if (meta is None or row[1] != month or meta["ingest_sequence"] != sequence
                    or expected_count != count):
                raise SourceIntegrityError("Konfirmasi publikasi tidak cocok dengan registry sumber.")
            if row[11] is not None and row[11] != published_at:
                raise SourceIntegrityError("Waktu publikasi UUID yang sama berubah.")
            if meta["delivery_metadata"] != packed:
                write.execute(source_db, """UPDATE source_runs SET delivered_at=COALESCE(delivered_at,%s),
                    delivery_metadata=%s WHERE run_id=%s""",
                    (published_at, json.dumps(packed, ensure_ascii=False, separators=(",", ":")), identity))
                acknowledged += 1
            if status != "published" or meta["status"] != "completed" or meta["payload_deleted_at"]:
                continue
            owner_id = payload_owner(meta, lambda key: _metadata(_registry_row(source_db, key)))
            older = write.execute(source_db, """SELECT run_id FROM source_runs
                WHERE period_month=%s AND status='completed' AND ingest_sequence<%s
                AND payload_deleted_at IS NULL AND run_id<>%s AND run_id<>%s""",
                (month, sequence, identity, owner_id))
            if not older:
                continue
            available = write.execute(source_db, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (owner_id,))[0][0]
            if available != meta["record_count"]:
                raise SourceIntegrityError("Sumber hasil terbit tidak lengkap; payload lama dipertahankan.")
            for offset in range(0, len(older), INSERT_BATCH_SIZE):
                batch = tuple(item[0] for item in older[offset:offset + INSERT_BATCH_SIZE])
                placeholders = ",".join(["%s"] * len(batch))
                write.execute(source_db, f"DELETE FROM source_records WHERE run_id IN ({placeholders})", batch)
                write.execute(source_db, f"""UPDATE source_runs SET payload_deleted_at=UTC_TIMESTAMP(6),
                    replaced_by_run_id=%s WHERE run_id IN ({placeholders}) AND payload_deleted_at IS NULL""",
                    (identity, *batch))
                retired += len(batch)
        source_db.commit()
        return {"acknowledged": acknowledged, "retired": retired}
    except BaseException:
        try:
            source_db.rollback()
        except mysql.connector.Error as cleanup_error:
            logger.warning("Source rollback acknowledgement unavailable (%s).", type(cleanup_error).__name__)
        raise
    finally:
        try:
            if held:
                write.execute(source_db, "SELECT RELEASE_LOCK(%s)", (lock,))
        except mysql.connector.Error as cleanup_error:
            logger.warning("Source maintenance lock released by session cleanup (%s).", type(cleanup_error).__name__)
        finally:
            source_db.close()


def _canonical_run_id(value):
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("run_id harus berupa UUID.") from exc


def _month_date(value):
    if isinstance(value, datetime):
        value = value.date()
    elif isinstance(value, str):
        try:
            parsed = datetime.strptime(value, "%Y-%m")  # noqa: DTZ007 - month, not an instant
            if parsed.strftime("%Y-%m") != value:
                raise ValueError
            value = parsed.date()
        except ValueError as exc:
            raise ValueError("Bulan harus YYYY-MM.") from exc
    if not isinstance(value, date) or value.day != 1:
        raise ValueError("Bulan harus tanggal pertama pada bulan yang diminta.")
    return value


def _source_name(value):
    if not isinstance(value, str) or not value or len(value) > 32:
        raise ValueError("source harus berisi 1 sampai 32 karakter.")
    return value


def _connect(connect_fn=None):
    connector = connection.connect if connect_fn is None else connect_fn
    conn = connector("source")
    return TimedConnection(conn) if current() else conn


def _registry_row(conn, run_id):
    rows = write.execute(conn, f"SELECT {RUN_COLUMNS} FROM source_runs WHERE run_id=%s", (run_id,))
    return rows[0] if rows else None


def _metadata(row):
    if row is None:
        return None
    (run_id, month, source, status, started, finished, count, error, sequence,
     deleted_at, replaced_by, delivered_at, legacy, delivery) = row
    return {
        "run_id": str(UUID(str(run_id))),
        "month": month.strftime("%Y-%m"),
        "source": source,
        "status": status,
        "started_at": started.isoformat() + "Z" if started else None,
        "finished_at": finished.isoformat() + "Z" if finished else None,
        "record_count": int(count),
        "error": error,
        "ingest_sequence": int(sequence),
        "payload_deleted_at": deleted_at.isoformat() + "Z" if deleted_at else None,
        "replaced_by_run_id": replaced_by,
        "delivered_at": delivered_at.isoformat() + "Z" if delivered_at else None,
        "legacy_metadata": decode_legacy_metadata(legacy),
        "delivery_metadata": decode_run_metadata(delivery),
    }


def _validate_records(records, month):
    frame = file_loader.normalize(records)
    file_loader.periksa_siap_diperiksa(frame)
    write.validate_month(frame, month)
    # Encode without write.clean(): preserve JSON field names, values, nulls,
    # nested data, and unknown fields exactly as supplied by the source.
    encoded = [json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
               for row in records]
    return encoded


def _mark_failed(conn, run_id, error="InterruptedIngest"):
    conn.rollback()
    row = _registry_row(conn, run_id)
    if row is None or row[3] != "running":
        return
    count = write.execute(conn, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (run_id,))[0][0]
    if count:
        raise SourceIntegrityError("Run running memiliki record sumber; tidak mengubah status atau payload.")
    write.execute(conn, """UPDATE source_runs SET status='failed',finished_at=UTC_TIMESTAMP(6),
        record_count=0,error_message=%s WHERE run_id=%s AND status='running'""", (error, run_id))
    conn.commit()


def ingest(records, month, source, run_id, connect=None, on_started=None):
    return ingest_from_loader(lambda: records, month, source, run_id, connect, on_started)


@action("source.ingest.commit")
def ingest_from_loader(load_records, month, source, run_id, connect=None, on_started=None):
    """Validate and atomically persist raw source records on DB1.

    The durable ``completed`` marker and all ``source_records`` rows share one
    transaction. This function opens only the ``source`` connection role.
    """
    canonical_id = _canonical_run_id(run_id)
    month = _month_date(month)
    source = _source_name(source)
    storage_id = canonical_id

    conn = _connect(connect)
    try:
        with write.worker_lock(conn):
            write.assert_lock(conn)
            existing = _registry_row(conn, storage_id)
            if existing is not None:
                if existing[1] != month or existing[2] != source:
                    raise RunIdConflict("run_id sudah dipakai untuk bulan atau sumber lain.")
                if existing[3] != "running":
                    raise RunAlreadyExists(_metadata(existing))
                existing_count = write.execute(
                    conn, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (storage_id,)
                )[0][0]
                if existing_count:
                    raise SourceIntegrityError(
                        "Run running memiliki record sumber; tidak melanjutkan penggantian payload."
                    )
                # A lock acquisition proves the previous worker no longer owns DB1.
                # An empty running run can safely resume with the same UUID.
                conn.commit()
            else:
                write.execute(conn, """INSERT INTO source_runs
                    (run_id,period_month,source,status,started_at,finished_at,record_count)
                    VALUES (%s,%s,%s,'running',UTC_TIMESTAMP(6),NULL,0)""",
                    (storage_id, month, source))
                conn.commit()

            started = _metadata(_registry_row(conn, storage_id))
            if on_started is not None:
                on_started(started)

            try:
                # Validate the input contract and requested month. Quality checks
                # and report construction run only in the background builder.
                encoded = _validate_records(load_records(), month)
                sql = "INSERT INTO source_records (run_id,row_no,payload) VALUES (%s,%s,%s)"
                for offset in range(0, len(encoded), INSERT_BATCH_SIZE):
                    batch = [(storage_id, offset + index + 1, payload)
                             for index, payload in enumerate(encoded[offset:offset + INSERT_BATCH_SIZE])]
                    write.execute(conn, sql, batch, many=True)
                write.execute(conn, """UPDATE source_runs SET status='completed',
                    finished_at=UTC_TIMESTAMP(6),record_count=%s WHERE run_id=%s AND status='running'""",
                    (len(encoded), storage_id))
                conn.commit()
            except BaseException as exc:
                try:
                    _mark_failed(conn, storage_id, type(exc).__name__)
                except Exception:  # noqa: BLE001 - preserve the original failure
                    conn.rollback()
                raise

            completed = _registry_row(conn, storage_id)
            if completed is None or completed[3] != "completed" or int(completed[6]) != len(encoded):
                raise SourceIntegrityError("Registry completed tidak cocok dengan payload sumber.")
            return _metadata(completed)
    finally:
        conn.close()


def recover_interrupted(conn, run_id=None):
    """Mark empty running runs failed; caller must hold the DB1 worker lock."""
    write.assert_lock(conn)
    params = ()
    where = "status='running'"
    if run_id is not None:
        where += " AND run_id=%s"
        params = (_canonical_run_id(run_id),)
    rows = write.execute(conn, f"SELECT run_id FROM source_runs WHERE {where}", params)
    recovered = []
    for (identity,) in rows:
        count = write.execute(conn, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (identity,))[0][0]
        if count:
            raise SourceIntegrityError("Run running memiliki record sumber; tidak mengubah status atau payload.")
        write.execute(conn, """UPDATE source_runs SET status='failed',finished_at=UTC_TIMESTAMP(6),
            record_count=0,error_message='InterruptedIngest' WHERE run_id=%s AND status='running'""", (identity,))
        recovered.append(str(UUID(str(identity))))
    conn.commit()
    return recovered


def get_run(run_id, connect=None):
    identity = _canonical_run_id(run_id)
    conn = _connect(connect)
    try:
        return _metadata(_registry_row(conn, identity))
    finally:
        conn.close()


def get_status(run_id, connect=None):
    """Alias for the registry lookup used by the ETL control plane."""
    return get_run(run_id, connect)


def _read_payloads(conn, run_id, expected_count):
    rows = write.execute(conn, """SELECT row_no,payload FROM source_records
        WHERE run_id=%s ORDER BY row_no""", (run_id,))
    if len(rows) != expected_count or any(int(row_no) != index for index, (row_no, _) in enumerate(rows, 1)):
        raise SourceIntegrityError("Jumlah atau urutan record sumber tidak cocok dengan registry.")
    result = []
    for _, payload in rows:
        if isinstance(payload, (str, bytes, bytearray)):
            result.append(json.loads(payload))
        else:
            result.append(payload)
    return result


def get_completed(run_id, connect=None):
    """Return ``(metadata, raw_records)`` only for a committed completed run."""
    identity = _canonical_run_id(run_id)
    conn = _connect(connect)
    try:
        conn.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        row = _registry_row(conn, identity)
        if row is None or row[3] != "completed" or row[9] is not None:
            return None
        metadata = _metadata(row)
        owner = payload_owner(metadata, lambda key: _metadata(_registry_row(conn, key)))
        records = _read_payloads(conn, owner, metadata["record_count"])
        return metadata, records
    finally:
        conn.close()


def latest_completed_runs(month=None, connect=None):
    """Return the latest completed source run per month, newest month first."""
    month_date = _month_date(month) if month is not None else None
    conn = _connect(connect)
    try:
        where, params = "status='completed' AND payload_deleted_at IS NULL", ()
        if month_date is not None:
            where += " AND period_month=%s"
            params = (month_date,)
        rows = write.execute(conn, f"""SELECT {RUN_COLUMNS} FROM source_runs WHERE {where}
            ORDER BY period_month DESC,ingest_sequence DESC""", params)
        latest, seen = [], set()
        for row in rows:
            if row[1] in seen:
                continue
            seen.add(row[1])
            latest.append(_metadata(row))
        return latest
    finally:
        conn.close()


def latest_completed(month=None, connect=None):
    """Return latest completed run and raw records, optionally for one month."""
    month_date = _month_date(month) if month is not None else None
    conn = _connect(connect)
    try:
        conn.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        where, params = "status='completed' AND payload_deleted_at IS NULL", ()
        if month_date is not None:
            where += " AND period_month=%s"
            params = (month_date,)
        rows = write.execute(conn, f"""SELECT {RUN_COLUMNS} FROM source_runs WHERE {where}
            ORDER BY ingest_sequence DESC LIMIT 1""", params)
        if not rows:
            return None
        row = rows[0]
        metadata = _metadata(row)
        owner = payload_owner(metadata, lambda key: _metadata(_registry_row(conn, key)))
        records = _read_payloads(conn, owner, metadata["record_count"])
        return metadata, records
    finally:
        conn.close()
