from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime
import hashlib
import json
import logging
from typing import Any, cast
from uuid import UUID

import mysql.connector

import config
from etl_trace import TimedConnection, current, span
from ingest import file_loader
from store import connection, write
from store.errors import (
    RunAlreadyExists as RunAlreadyExists,
    RunIdConflict as RunIdConflict,
    SourceIntegrityError as SourceIntegrityError,
)

# --- CONSTANTS & ERRORS ---

RUN_COLUMNS = (
    "run_id,period_month,source,status,started_at,finished_at,record_count,error_message,ingest_sequence,"
    "payload_deleted_at,replaced_by_run_id,delivered_at,legacy_metadata,delivery_metadata"
)
RUN_METADATA_COLUMNS = (
    "run_id", "period_month", "source", "status", "started_at", "finished_at", "published_at",
    "phase", "progress_pct", "error_message", "schema_version", "input_digest",
    "processing_digest", "result_run_id", "payload_deleted_at", "source_stamp", "record_count",
)
INSERT_BATCH_SIZE = 250
logger = logging.getLogger(__name__)


class RunNotCompleted(LookupError):
    pass


# --- METADATA & OWNERSHIP HELPERS ---

# Function to serialize run metadata columns into JSON-safe values, because source_runs stores delivery acks
def encode_run_metadata(values: Sequence[Any]) -> dict[str, Any]:
    if len(values) != len(RUN_METADATA_COLUMNS):
        raise SourceIntegrityError("Jumlah kolom metadata run tidak cocok.")
    result: dict[str, Any] = {}
    for key, value in zip(RUN_METADATA_COLUMNS, values):
        if isinstance(value, (date, datetime)):
            value = value.isoformat()
        elif isinstance(value, (bytes, bytearray)):
            value = bytes(value).hex()
        result[key] = value
    return result


# Function to parse and validate stored run metadata JSON, because recovery trusts only exact schema keys
def decode_run_metadata(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes, bytearray)):
        value = json.loads(value)
    if not isinstance(value, dict):
        raise SourceIntegrityError("Bentuk metadata publikasi tidak cocok.")
    raw_dict = cast(dict[Any, Any], value)
    if set(raw_dict) != set(RUN_METADATA_COLUMNS):
        raise SourceIntegrityError("Bentuk metadata publikasi tidak cocok.")
    return {str(k): v for k, v in raw_dict.items()}


# Function to restore native Python dates and binary digests from packed metadata, because runs inserts typed values
def restore_run_metadata(value: Any) -> tuple[Any, ...]:
    packed = decode_run_metadata(value)
    if packed is None:
        raise SourceIntegrityError("Metadata run untuk pemulihan tidak tersedia.")
    result: list[Any] = []
    for key in RUN_METADATA_COLUMNS:
        item = packed[key]
        if item is None:
            result.append(None)
            continue
        if key == "period_month":
            item = date.fromisoformat(item)
        elif key in {"started_at", "finished_at", "published_at", "payload_deleted_at"}:
            item = datetime.fromisoformat(item)
        elif key in {"input_digest", "processing_digest"}:
            item = bytes.fromhex(item)
        result.append(item)
    return tuple(result)


# Function to decode migrated legacy source metadata, because historical rows reference an external payload owner
def decode_legacy_metadata(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes, bytearray)):
        try:
            value = json.loads(value)
        except (ValueError, TypeError) as exc:
            raise SourceIntegrityError("Metadata migrasi sumber tidak terbaca.") from exc
    if not isinstance(value, dict):
        raise SourceIntegrityError("Format metadata migrasi sumber tidak dikenal.")
    raw_dict = cast(dict[Any, Any], value)
    if (
        raw_dict.get("format") != "cqrs-legacy-source-v1"
        or not isinstance(raw_dict.get("run"), dict)
        or "payload_owner_run_id" not in raw_dict
    ):
        raise SourceIntegrityError("Format metadata migrasi sumber tidak dikenal.")
    return {str(k): v for k, v in raw_dict.items()}


# Function to resolve which completed run_id holds the source_records rows, because legacy aliases share payloads
def payload_owner(metadata: dict[str, Any], lookup: Callable[[str], dict[str, Any] | None]) -> str:
    if metadata["status"] != "completed" or metadata.get("payload_deleted_at") is not None:
        raise RunNotCompleted("Payload sumber tidak tersedia pada versi ini.")
    legacy = metadata.get("legacy_metadata")
    owner_id = str(legacy["payload_owner_run_id"] if legacy is not None else metadata["run_id"])
    if owner_id == metadata["run_id"]:
        return owner_id
    owner = lookup(owner_id)
    if (
        owner is None or owner["month"] != metadata["month"]
        or owner["status"] != "completed"
        or owner.get("payload_deleted_at") is not None
        or owner["record_count"] != metadata["record_count"]
    ):
        raise SourceIntegrityError("Rujukan pemilik sumber tidak sah.")
    # Refuse alias chains here, otherwise payload deletion turns into a mess.
    parent = owner.get("legacy_metadata")
    if parent is not None and parent["payload_owner_run_id"] != owner_id:
        raise SourceIntegrityError("Rantai pemilik sumber tidak diperbolehkan.")
    return owner_id


# --- RETENTION & DELIVERY RECONCILIATION ---

# Function to record one dashboard publication ack and retire older payloads, because source DB tracks retention safely
def _apply_acknowledgement(source_db: Any, acknowledgement: Sequence[Any]) -> tuple[int, int]:
    # Validate that the dashboard run matches the source registry before updating delivery metadata.
    result_values, sequence = acknowledgement[:-1], acknowledgement[-1]
    packed = encode_run_metadata(result_values)
    identity, month, status = result_values[0], result_values[1], result_values[3]
    published_at, count = result_values[6], result_values[-1]
    row = _registry_row(source_db, identity)
    meta = row_metadata(row)
    if meta is None or row is None:
        raise SourceIntegrityError("Konfirmasi publikasi tidak cocok dengan registry sumber.")
    if meta["legacy_metadata"] is not None:
        expected_count = meta["legacy_metadata"]["run"]["record_count"]
    else:
        expected_count = meta["record_count"]
    if row[1] != month or meta["ingest_sequence"] != sequence or expected_count != count:
        raise SourceIntegrityError("Konfirmasi publikasi tidak cocok dengan registry sumber.")
    if row[11] is not None and row[11] != published_at:
        raise SourceIntegrityError("Waktu publikasi UUID yang sama berubah.")

    ack_delta = 0
    if meta["delivery_metadata"] != packed:
        write.execute(
            source_db,
            "UPDATE source_runs SET delivered_at=COALESCE(delivered_at,%s), delivery_metadata=%s WHERE run_id=%s",
            (published_at, json.dumps(packed, ensure_ascii=False, separators=(",", ":")), identity),
        )
        ack_delta = 1

    if status != "published" or meta["status"] != "completed" or meta["payload_deleted_at"]:
        return ack_delta, 0

    # Function to resolve owner metadata from the same source connection, because payload_owner takes a callback
    def lookup_meta(key: str) -> dict[str, Any] | None:
        return row_metadata(_registry_row(source_db, key))

    owner_id = payload_owner(meta, lookup_meta)
    older = write.execute(
        source_db,
        "SELECT run_id FROM source_runs WHERE period_month=%s AND status='completed' AND ingest_sequence<%s "
        "AND payload_deleted_at IS NULL AND run_id<>%s AND run_id<>%s",
        (month, sequence, identity, owner_id),
    )
    if not older:
        return ack_delta, 0
    available = write.execute(source_db, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (owner_id,))[0][0]
    if available != meta["record_count"]:
        raise SourceIntegrityError("Sumber hasil terbit tidak lengkap; payload lama dipertahankan.")

    # Delete older same-month payloads in batches once the new owner payload count is verified.
    retired_delta = 0
    for offset in range(0, len(older), INSERT_BATCH_SIZE):
        batch = tuple(item[0] for item in older[offset:offset + INSERT_BATCH_SIZE])
        placeholders = ",".join(["%s"] * len(batch))
        write.execute(source_db, f"DELETE FROM source_records WHERE run_id IN ({placeholders})", batch)
        write.execute(
            source_db,
            f"UPDATE source_runs SET payload_deleted_at=UTC_TIMESTAMP(6), replaced_by_run_id=%s "
            f"WHERE run_id IN ({placeholders}) AND payload_deleted_at IS NULL",
            (identity, *batch),
        )
        retired_delta += len(batch)
    return ack_delta, retired_delta


# Function to sync publication receipts from dashboard DB to source DB, because old payloads await confirmation before purge
def reconcile_deliveries(connect: Callable[[str], Any] | None = None, *, stop_event: Any = None) -> dict[str, Any]:
    connector = connection.connect if connect is None else connect
    dashboard: Any = connector("read")
    try:
        fields = ",".join("r." + name for name in RUN_METADATA_COLUMNS)
        acknowledgements = write.execute(
            dashboard,
            f"SELECT {fields},c.source_sequence FROM runs r "
            "JOIN builder_checkpoints c ON c.run_id=r.run_id "
            "WHERE r.status IN ('published','superseded','failed') ORDER BY c.source_sequence",
        )
    finally:
        dashboard.close()
    if stop_event is not None and stop_event.is_set():
        return {"stopped": True, "acknowledged": 0, "retired": 0}
    if not acknowledgements:
        return {"acknowledged": 0, "retired": 0}

    # Acquire a separate retention lock so delivery reconciliation never blocks active ingest.
    source_db: Any = connector("source")
    lock: str | None = None
    held = False
    try:
        name = str(write.execute(source_db, "SELECT DATABASE()")[0][0])
        lock = "airline-source-retention:" + hashlib.sha256(name.encode()).hexdigest()[:36]
        if write.execute(source_db, "SELECT GET_LOCK(%s,0)", (lock,))[0][0] != 1:
            return {"busy": True, "acknowledged": 0, "retired": 0}
        held = True
        acknowledged = retired = 0
        for acknowledgement in acknowledgements:
            if stop_event is not None and stop_event.is_set():
                source_db.rollback()
                return {"stopped": True, "acknowledged": 0, "retired": 0}
            ack_delta, ret_delta = _apply_acknowledgement(source_db, acknowledgement)
            acknowledged += ack_delta
            retired += ret_delta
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
            if held and lock is not None:
                write.execute(source_db, "SELECT RELEASE_LOCK(%s)", (lock,))
        except mysql.connector.Error as cleanup_error:
            logger.warning("Source maintenance lock released by session cleanup (%s).", type(cleanup_error).__name__)
        finally:
            source_db.close()


# --- SOURCE DB HELPERS ---

# Function to validate the source tag string, because DB schema limits source names to 32 chars
def _source_name(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 32:
        raise ValueError("source harus berisi 1 sampai 32 karakter.")
    return value


# Function to open a source DB connection with optional tracing, because callers share one connector
def _connect(connect_fn: Callable[[str], Any] | None = None) -> Any:
    connector = connection.connect if connect_fn is None else connect_fn
    conn: Any = connector("source")
    return TimedConnection(conn) if current() else conn


# Function to fetch one source_runs row by run_id, because multiple flows inspect registry state
def _registry_row(conn: Any, run_id: str) -> Any:
    rows = write.execute(conn, f"SELECT {RUN_COLUMNS} FROM source_runs WHERE run_id=%s", (run_id,))
    return rows[0] if rows else None


# Function to unpack a source_runs tuple into a structured dict, because callers need JSON-ready timestamps
def row_metadata(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    (
        run_id, month, source, status, started, finished, count, error, sequence,
        deleted_at, replaced_by, delivered_at, legacy, delivery,
    ) = row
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


# Function to normalize, validate, and serialize raw records, because bad months or empty batches abort ingest
def _validate_records(records: Iterable[dict[str, Any]], month: date) -> list[str]:
    raw_list = list(records)
    frame = file_loader.normalize(raw_list)
    file_loader.check_ready(frame)
    write.validate_month(frame, month)
    # Encode raw objects directly so unknown keys, nulls, and types stay untouched.
    return [json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) for row in raw_list]


# Function to mark a running source_runs row as failed without clobbering existing payloads, because interrupts must fail loudly
def _mark_failed(conn: Any, run_id: str, error: str = "InterruptedIngest") -> None:
    conn.rollback()
    row = _registry_row(conn, run_id)
    if row is None or row[3] != "running":
        return
    if write.execute(conn, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (run_id,))[0][0]:
        raise SourceIntegrityError("Run running memiliki record sumber; tidak mengubah status atau payload.")
    write.execute(
        conn,
        "UPDATE source_runs SET status='failed',finished_at=UTC_TIMESTAMP(6),"
        "record_count=0,error_message=%s WHERE run_id=%s AND status='running'",
        (error, run_id),
    )
    conn.commit()


# --- INGEST, RECOVERY & READS ---

# Function to ingest an in-memory iterable of source records, because callers may already hold parsed rows
def ingest(
    records: Iterable[dict[str, Any]],
    month: object,
    source: str,
    run_id: object,
    connect: Callable[[str], Any] | None = None,
    on_started: Callable[[dict[str, Any] | None], Any] | None = None,
) -> dict[str, Any]:
    # Function to wrap the already-loaded iterable as a loader callback, because ingest_from_loader drives locking
    def load_records() -> Iterable[dict[str, Any]]:
        return records

    return ingest_from_loader(load_records, month, source, run_id, connect, on_started)


# Function to claim the worker lock, record a running receipt, and commit validated source rows, because ingest is idempotent per run_id
def ingest_from_loader(
    load_records: Callable[[], Iterable[dict[str, Any]]],
    month: object,
    source: str,
    run_id: object,
    connect: Callable[[str], Any] | None = None,
    on_started: Callable[[dict[str, Any] | None], Any] | None = None,
) -> dict[str, Any]:
    with span("source.ingest.commit"):
        canonical_id = config.parse_run_id(run_id)
        month_date = config.parse_month(month)
        source = _source_name(source)

        conn = _connect(connect)
        try:
            with write.worker_lock(conn):
                # Claim or resume an empty running registry entry before notifying caller of intake.
                write.assert_lock(conn)
                existing = _registry_row(conn, canonical_id)
                if existing is not None:
                    if existing[1] != month_date or existing[2] != source:
                        raise RunIdConflict("run_id sudah dipakai untuk bulan atau sumber lain.")
                    if existing[3] != "running":
                        existing_meta = row_metadata(existing)
                        assert existing_meta is not None
                        raise RunAlreadyExists(existing_meta, prefix="Source run")
                    if write.execute(conn, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (canonical_id,))[0][0]:
                        raise SourceIntegrityError("Run running memiliki record sumber; tidak melanjutkan penggantian payload.")
                    # Lock ownership guarantees no live worker exists; an empty running row can resume.
                    conn.commit()
                else:
                    write.execute(
                        conn,
                        "INSERT INTO source_runs (run_id,period_month,source,status,started_at,finished_at,record_count) "
                        "VALUES (%s,%s,%s,'running',UTC_TIMESTAMP(6),NULL,0)",
                        (canonical_id, month_date, source),
                    )
                    conn.commit()

                started = row_metadata(_registry_row(conn, canonical_id))
                if on_started is not None:
                    on_started(started)

                # Validate records and batch-insert them, rolling back to failed status on any abort.
                try:
                    encoded = _validate_records(load_records(), month_date)
                    sql = "INSERT INTO source_records (run_id,row_no,payload) VALUES (%s,%s,%s)"
                    for offset in range(0, len(encoded), INSERT_BATCH_SIZE):
                        batch = [(canonical_id, offset + idx + 1, item) for idx, item in enumerate(encoded[offset:offset + INSERT_BATCH_SIZE])]
                        write.execute(conn, sql, batch, many=True)
                    write.execute(
                        conn,
                        "UPDATE source_runs SET status='completed',finished_at=UTC_TIMESTAMP(6),record_count=%s "
                        "WHERE run_id=%s AND status='running'",
                        (len(encoded), canonical_id),
                    )
                    conn.commit()
                except BaseException as exc:
                    try:
                        _mark_failed(conn, canonical_id, type(exc).__name__)
                    except (mysql.connector.Error, OSError, SourceIntegrityError, RuntimeError) as cleanup_exc:
                        logger.warning("Source failed-run cleanup skipped (%s).", type(cleanup_exc).__name__)
                        try:
                            conn.rollback()
                        except (mysql.connector.Error, OSError):
                            pass
                    raise

                completed = _registry_row(conn, canonical_id)
                if completed is None or completed[3] != "completed" or int(completed[6]) != len(encoded):
                    raise SourceIntegrityError("Registry completed tidak cocok dengan payload sumber.")
                completed_meta = row_metadata(completed)
                assert completed_meta is not None
                return completed_meta
        finally:
            conn.close()


# Function to close out abandoned running source_runs rows, because worker crashes leave stale locks cleared
def recover_interrupted(conn: Any, run_id: object = None) -> list[str]:
    write.assert_lock(conn)
    params: tuple[Any, ...] = ()
    where = "status='running'"
    if run_id is not None:
        where += " AND run_id=%s"
        params = (config.parse_run_id(run_id),)
    rows = write.execute(conn, f"SELECT run_id FROM source_runs WHERE {where}", params)
    recovered: list[str] = []
    for (identity,) in rows:
        if write.execute(conn, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (identity,))[0][0]:
            raise SourceIntegrityError("Run running memiliki record sumber; tidak mengubah status atau payload.")
        write.execute(
            conn,
            "UPDATE source_runs SET status='failed',finished_at=UTC_TIMESTAMP(6),"
            "record_count=0,error_message='InterruptedIngest' WHERE run_id=%s AND status='running'",
            (identity,),
        )
        recovered.append(str(UUID(str(identity))))
    conn.commit()
    return recovered


# Function to read metadata for a single source run_id, because worker and API poll source intake state
def get_run(run_id: object, connect: Callable[[str], Any] | None = None) -> dict[str, Any] | None:
    identity = config.parse_run_id(run_id)
    conn = _connect(connect)
    try:
        return row_metadata(_registry_row(conn, identity))
    finally:
        conn.close()


# Function to alias get_run for legacy status callers, because tests and tools may invoke get_status
def get_status(run_id: object, connect: Callable[[str], Any] | None = None) -> dict[str, Any] | None:
    return get_run(run_id, connect)


# Function to read ordered source_records payloads and verify continuity, because partial rows indicate corruption
def read_payloads(conn: Any, run_id: str, expected_count: int) -> list[dict[str, Any]]:
    rows = write.execute(conn, "SELECT row_no,payload FROM source_records WHERE run_id=%s ORDER BY row_no", (run_id,))
    if len(rows) != expected_count or any(int(row_no) != idx for idx, (row_no, _) in enumerate(rows, 1)):
        raise SourceIntegrityError("Jumlah atau urutan record sumber tidak cocok dengan registry.")
    return [json.loads(p) if isinstance(p, (str, bytes, bytearray)) else p for _, p in rows]


# Function to fetch one completed run and its payloads inside a repeatable snapshot, because builder reads consistent slices
def get_completed(run_id: object, connect: Callable[[str], Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    identity = config.parse_run_id(run_id)
    conn = _connect(connect)
    try:
        conn.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        row = _registry_row(conn, identity)
        if row is None or row[3] != "completed" or row[9] is not None:
            return None
        metadata = row_metadata(row)
        assert metadata is not None

        # Function to resolve owner metadata from the active snapshot transaction, because payload_owner needs a callback
        def lookup_meta(key: str) -> dict[str, Any] | None:
            return row_metadata(_registry_row(conn, key))

        owner = payload_owner(metadata, lookup_meta)
        return metadata, read_payloads(conn, owner, metadata["record_count"])
    finally:
        conn.close()


# Function to return the newest unpurged completed run per month, because builder checks each month for pending work
def latest_completed_runs(month: object = None, connect: Callable[[str], Any] | None = None) -> list[dict[str, Any]]:
    month_date = config.parse_month(month) if month is not None else None
    conn = _connect(connect)
    try:
        where, params = "status='completed' AND payload_deleted_at IS NULL", ()
        if month_date is not None:
            where += " AND period_month=%s"
            params = (month_date,)
        rows = write.execute(conn, f"SELECT {RUN_COLUMNS} FROM source_runs WHERE {where} ORDER BY period_month DESC,ingest_sequence DESC", params)
        latest: list[dict[str, Any]] = []
        seen: set[Any] = set()
        for row in rows:
            if row[1] not in seen:
                seen.add(row[1])
                meta = row_metadata(row)
                if meta is not None:
                    latest.append(meta)
        return latest
    finally:
        conn.close()


# Function to fetch the newest unpurged completed run with its full payloads, because single-month rebuilds load directly
def latest_completed(month: object = None, connect: Callable[[str], Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    month_date = config.parse_month(month) if month is not None else None
    conn = _connect(connect)
    try:
        conn.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        where, params = "status='completed' AND payload_deleted_at IS NULL", ()
        if month_date is not None:
            where += " AND period_month=%s"
            params = (month_date,)
        rows = write.execute(conn, f"SELECT {RUN_COLUMNS} FROM source_runs WHERE {where} ORDER BY ingest_sequence DESC LIMIT 1", params)
        if not rows:
            return None
        metadata = row_metadata(rows[0])
        assert metadata is not None

        # Function to resolve owner metadata from the active snapshot transaction, because payload_owner needs a callback
        def lookup_meta(key: str) -> dict[str, Any] | None:
            return row_metadata(_registry_row(conn, key))

        owner = payload_owner(metadata, lookup_meta)
        return metadata, read_payloads(conn, owner, metadata["record_count"])
    finally:
        conn.close()
