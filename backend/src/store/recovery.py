from collections.abc import Callable, Iterable, Sequence
from typing import Any

from checker import reports, rows
import config
from ingest import normalizer
from store import connection, source, write

# --- CONSTANTS & ERRORS ---

DASHBOARD_TABLES = ("runs", "flights", "summaries")


class RecoveryError(RuntimeError):
    pass


# --- HELPERS ---

# Function to insert batched tuples into one DB2 table, because large months exceed single-packet sizes
def _insert(conn: Any, table: str, columns: Sequence[str], records: Iterable[tuple[Any, ...]]) -> None:
    statement = f"INSERT INTO `{table}` ({','.join(columns)}) VALUES ({','.join(['%s'] * len(columns))})"
    batch: list[tuple[Any, ...]] = []
    for row in records:
        batch.append(row)
        if len(batch) == 250:                 # flush every 250 rows to keep packets bounded
            write.execute(conn, statement, batch, many=True)
            batch = []
    if batch:
        write.execute(conn, statement, batch, many=True)


# Function to derive the restored builder checkpoint status for one source row, because DB2 rebuilds all run states
def _restored_build_status(meta: dict[str, Any], known: dict[str, dict[str, Any]]) -> str:
    identity = str(meta["run_id"])
    if identity in known:
        return str(known[identity]["status"])
    status = meta["status"]
    if status == "failed":
        return "failed"
    if meta["payload_deleted_at"] is not None:
        return "superseded"
    if status == "completed":
        return "pending"
    return "waiting"


# --- PUBLIC RECOVERY ---

# Function to rebuild an empty DB2 dashboard database from DB1 source history, because DB1 owns durable history
def restore_history(dashboard: Any, *, connect: Callable[[str], Any] = connection.connect) -> None:
    if any(write.execute(dashboard, f"SELECT 1 FROM {table} LIMIT 1") for table in DASHBOARD_TABLES):
        raise RecoveryError("An unverified nonempty dashboard cannot be overwritten during recovery")
    source_db = connect("source_read")
    try:
        # Take a consistent read-only snapshot of DB1 so registry and payloads stay aligned
        source_db.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        registry_rows = write.execute(source_db, f"SELECT {source.RUN_COLUMNS} FROM source_runs ORDER BY ingest_sequence")
        registry: dict[str, dict[str, Any]] = {}
        for row in registry_rows:
            meta = source.row_metadata(row)
            assert meta is not None
            registry[str(row[0])] = meta

        # This part unpacks persisted run metadata rows from DB1 delivery receipts
        known: dict[str, dict[str, Any]] = {}
        for identity, meta in registry.items():
            packed = meta["delivery_metadata"]
            if packed is not None:
                run_meta: dict[str, Any] = dict(zip(source.RUN_METADATA_COLUMNS, source.restore_run_metadata(packed)))
                if run_meta["run_id"] != identity:
                    raise RecoveryError("Restored execution metadata identifies another source run")
                known[identity] = run_meta

        # This part restores runs rows in one batch from DB1 delivery receipts
        records = [tuple(run_meta[col] for col in source.RUN_METADATA_COLUMNS) for run_meta in known.values()]
        _insert(dashboard, "runs", source.RUN_METADATA_COLUMNS, records)

        # This part recomputes flights and summaries for every non-deleted published or superseded run
        table_columns = {
            table: [str(col[0]) for col in write.execute(dashboard, f"SHOW COLUMNS FROM `{table}`") if "GENERATED" not in str(col[5])]
            for table in ("flights", "summaries")
        }
        for identity, run_meta in known.items():
            if run_meta["status"] not in ("published", "superseded") or run_meta["payload_deleted_at"] is not None:
                continue
            if run_meta["schema_version"] != config.SCHEMA_VERSION:
                raise RecoveryError("Recovery requires the original supported result-format version")
            meta = registry[identity]
            raw = source.read_payloads(source_db, identity, meta["record_count"])
            frame = normalizer.normalize(raw)
            del raw                           # release raw JSON list before checking pandas frames
            normalizer.check_ready(frame)
            write.validate_month(frame, run_meta["period_month"])
            checked = rows.build(frame)
            report = reports.build(checked)
            flights_data, summaries_data = write.payloads(checked, report, identity)
            for table, data in (("flights", flights_data), ("summaries", summaries_data)):
                _insert(dashboard, table, table_columns[table], data)
                if write.execute(dashboard, f"SELECT COUNT(*) FROM `{table}` WHERE run_id=%s", (identity,))[0][0] != len(data):
                    raise RecoveryError("Restored payload count mismatch: " + table)

        # This part populates builder_checkpoints so builder polling resumes seamlessly
        for row in registry_rows:
            run_id, period_month, src, src_status, started_at, finished_at, record_count, _err, ingest_seq = row[:9]
            meta = registry[str(run_id)]
            state = _restored_build_status(meta, known)
            write.execute(
                dashboard,
                """INSERT INTO builder_checkpoints
                (run_id,period_month,source,source_status,source_started_at,source_finished_at,source_record_count,
                 source_sequence,build_status,attempts,last_error)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s)""",
                (run_id, period_month, src, src_status, started_at, finished_at, record_count, ingest_seq, state, meta["error"]),
            )
        dashboard.commit()
    except BaseException:
        dashboard.rollback()
        raise
    finally:
        source_db.close()
