from collections.abc import Callable, Iterable, Sequence
from typing import Any

from checker import reports, rows
import config
from ingest import file_loader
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
def _restored_build_status(row: Any, known: dict[str, tuple[Any, ...]]) -> str:
    identity = str(row[0])
    if identity in known:
        return str(known[identity][3])
    if row[3] == "failed":
        return "failed"
    if row[9] is not None or row[3] == "metadata_only":
        return "superseded"
    if row[3] == "completed":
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

        # This part unpacks persisted run metadata rows from DB1 delivery/legacy fields
        known: dict[str, tuple[Any, ...]] = {}
        for identity, meta in registry.items():
            packed = meta["delivery_metadata"]
            if packed is None and meta["legacy_metadata"] is not None:
                packed = meta["legacy_metadata"]["run"]
            if packed is not None:
                values = source.restore_run_metadata(packed)
                if values[0] != identity:
                    raise RecoveryError("Restored execution metadata identifies another source run")
                known[identity] = values

        # This part inserts runs with result_run_id cleared first so self-referencing FK order never fails
        records: list[tuple[Any, ...]] = []
        references: list[tuple[Any, str]] = []
        for identity, values in known.items():
            item = list(values)
            if item[13] is not None:
                references.append((item[13], identity))
                item[13] = None
            records.append(tuple(item))
        _insert(dashboard, "runs", source.RUN_METADATA_COLUMNS, records)
        for owner, identity in references:
            write.execute(dashboard, "UPDATE runs SET result_run_id=%s WHERE run_id=%s", (owner, identity))

        # This part recomputes flights and summaries for every non-deleted root published/superseded run
        for identity, values in known.items():
            if values[3] not in ("published", "superseded") or values[13] is not None or values[14] is not None:
                continue
            if values[10] != config.SCHEMA_VERSION:
                raise RecoveryError("Recovery requires the original supported result-format version")
            meta = registry[identity]
            owner = source.payload_owner(meta, registry.get)
            raw = source.read_payloads(source_db, owner, meta["record_count"])
            frame = file_loader.normalize(raw)
            del raw                           # release raw JSON list before checking pandas frames
            file_loader.check_ready(frame)
            write.validate_month(frame, values[1])
            checked = rows.build(frame, preserve_airline_codes=(meta["legacy_metadata"] is not None))
            report = reports.build(checked)
            flights_data, _, _, summaries_data = write.payloads(
                checked, report, identity, include_source=False, include_detail_tables=False,
            )
            for table, data in (("flights", flights_data), ("summaries", summaries_data)):
                columns = [str(row[0]) for row in write.execute(dashboard, f"SHOW COLUMNS FROM `{table}`") if "GENERATED" not in str(row[5])]
                _insert(dashboard, table, columns, data)
                if write.execute(dashboard, f"SELECT COUNT(*) FROM `{table}` WHERE run_id=%s", (identity,))[0][0] != len(data):
                    raise RecoveryError("Restored payload count mismatch: " + table)

        # This part populates builder_checkpoints so builder polling resumes seamlessly
        for row in registry_rows:
            identity = str(row[0])
            meta = registry[identity]
            state = _restored_build_status(row, known)
            snapshot_id = meta["legacy_metadata"]["migration_id"] if meta["legacy_metadata"] is not None else None
            write.execute(
                dashboard,
                """INSERT INTO builder_checkpoints
                (run_id,period_month,source,source_status,source_started_at,source_finished_at,source_record_count,
                 source_sequence,build_status,attempts,last_error,migration_snapshot_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s)""",
                (row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[8], state, meta["error"], snapshot_id),
            )
        dashboard.commit()
    except BaseException:
        dashboard.rollback()
        raise
    finally:
        source_db.close()
