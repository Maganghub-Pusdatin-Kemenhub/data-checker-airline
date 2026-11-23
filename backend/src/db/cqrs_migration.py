"""Copy the original database into empty CQRS targets without changing it.

The retained typed snapshot is a migration/backup artifact. Dashboard requests
never read it. Data is committed independently on each target and verified before
a target is considered ready. Repeating the same snapshot verifies rather than
overwrites existing data.
"""

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import config
from db import connection, source, write
from db.result_migration import _json_value, _restore_typed, _typed

LEGACY_TABLES = ("runs", "flights", "nationality_entries", "flags", "summaries")
DASHBOARD_TABLES = ("runs", "flights", "summaries")
TABLES = DASHBOARD_TABLES
JSON_COLUMNS = {"runs": set(), "flights": {"record_payload", "row_result"},
                "nationality_entries": set(), "flags": set(), "summaries": {"payload"}}
ORDER_COLUMNS = {"runs": "started_at,run_id", "flights": "run_id,row_no",
                 "nationality_entries": "run_id,row_no,entry_no", "flags": "run_id,row_no,flag_code",
                 "summaries": "run_id,summary_key"}
SCHEMAS = Path(__file__).resolve().parent


class MigrationError(RuntimeError):
    pass


def canonical_row(columns, values, json_columns):
    normalized = [[name, _typed(_json_value(value) if name in json_columns else value)]
                  for name, value in zip(columns, values)]
    return json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _save(path, value):
    temporary = path.with_name(path.name + ".writing")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)


def _columns(conn, table):
    return write.execute(conn, f"SHOW COLUMNS FROM `{table}`")


def _identity(conn):
    return tuple(write.execute(conn, "SELECT @@server_uuid,DATABASE()")[0])


def _digest_table(conn, table, columns, json_columns, where="", params=()):
    digest = hashlib.sha256()
    count = 0
    with conn.cursor(buffered=False) as cursor:
        cursor.execute(f"SELECT {','.join(columns)} FROM `{table}` {where} ORDER BY {ORDER_COLUMNS[table]}", params)
        for row in cursor:
            digest.update(canonical_row(columns, row, json_columns) + b"\n")
            count += 1
    return {"rows": count, "sha256": digest.hexdigest()}


def _file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def capture(original, directory):
    """Export one read-only consistent snapshot, with hashes of every typed value."""
    directory.mkdir(parents=True, exist_ok=False)
    original.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
    try:
        if write.execute(original, "SELECT 1 FROM runs WHERE status='running' LIMIT 1"):
            raise MigrationError("A source run is active; migration must capture a completed state")
        manifest = {"format": "cqrs-migration-v1", "id": str(uuid4()),
                    "captured_at": datetime.now(timezone.utc).isoformat(),
                    "origin": list(_identity(original)), "tables": {}, "payloads": {}}
        run_ids = set()
        for table in LEGACY_TABLES:
            definition = _columns(original, table)
            columns = [row[0] for row in definition]
            insert_columns = [row[0] for row in definition if "GENERATED" not in row[5]]
            if table == "runs" and tuple(insert_columns) != source.RUN_METADATA_COLUMNS:
                raise MigrationError("Original run columns differ from the supported original schema")
            digest = hashlib.sha256()
            count = 0
            target = directory / (table + ".jsonl")
            with target.open("x", encoding="utf-8") as output, original.cursor(buffered=False) as cursor:
                cursor.execute(f"SELECT {','.join(columns)} FROM `{table}` ORDER BY {ORDER_COLUMNS[table]}")
                for row in cursor:
                    if table == "runs":
                        run_ids.add(row[columns.index("run_id")])
                    output.write(json.dumps(_typed(row), ensure_ascii=False, separators=(",", ":")) + "\n")
                    digest.update(canonical_row(columns, row, JSON_COLUMNS[table]) + b"\n")
                    count += 1
                    if table != "runs":
                        identity = row[columns.index("run_id")]
                        reduced = [(column, value) for column, value in zip(columns, row) if column != "record_payload"]
                        state = manifest["payloads"].setdefault(identity, {}).setdefault(table, {"rows": 0, "digest": hashlib.sha256()})
                        state["digest"].update(canonical_row([item[0] for item in reduced],
                                                           [item[1] for item in reduced], JSON_COLUMNS[table]) + b"\n")
                        state["rows"] += 1
            manifest["tables"][table] = {"columns": columns, "insert_columns": insert_columns,
                                          "json_columns": sorted(JSON_COLUMNS[table]), "rows": count,
                                          "sha256": digest.hexdigest(),
                                          "file_sha256": _file_hash(target)}
        for payload in manifest["payloads"].values():
            for state in payload.values():
                state["sha256"] = state.pop("digest").hexdigest()
        for identity in run_ids:
            states = manifest["payloads"].setdefault(identity, {})
            for table in LEGACY_TABLES[1:]:
                if table not in states:
                    states[table] = {"rows": 0, "sha256": hashlib.sha256().hexdigest()}
        _save(directory / "manifest.json", manifest)
        return manifest
    finally:
        original.rollback()


def snapshot_rows(directory, manifest, table):
    path = directory / (table + ".jsonl")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for line in stream:
            digest.update(line)
            yield tuple(_restore_typed(json.loads(line)))
    if digest.hexdigest() != manifest["tables"][table]["file_sha256"]:
        raise MigrationError("Migration snapshot file integrity failed: " + table)


def initialize_empty(conn, filenames):
    tables = write.execute(conn, "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()")
    statements = []
    expected_tables = set()
    for filename in filenames:
        text = "\n".join(line for line in (SCHEMAS / filename).read_text(encoding="utf-8").splitlines()
                         if not line.lstrip().startswith("--"))
        for statement in text.split(";"):
            if statement.strip():
                match = re.match(r"\s*CREATE TABLE (\w+)", statement)
                if not match:
                    raise MigrationError("Schema bootstrap contains an unexpected statement")
                expected_tables.add(match[1])
                statements.append(statement.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
    if {row[0] for row in tables} - expected_tables:
        raise MigrationError("Migration target contains unexpected tables; no objects were removed")
    for statement in statements:
        write.execute(conn, statement)
    conn.commit()


def _insert(conn, table, columns, records):
    statement = f"INSERT INTO `{table}` ({','.join(columns)}) VALUES ({','.join(['%s'] * len(columns))})"
    batch = []
    for row in records:
        batch.append(row)
        if len(batch) == 250:
            write.execute(conn, statement, batch, many=True)
            batch = []
    if batch:
        write.execute(conn, statement, batch, many=True)


def _run_records(directory, manifest):
    columns = manifest["tables"]["runs"]["columns"]
    runs = [dict(zip(columns, row)) for row in snapshot_rows(directory, manifest, "runs")]
    by_id = {run["run_id"]: run for run in runs}
    for run in runs:
        if str(UUID(run["run_id"])) != run["run_id"]:
            raise MigrationError("Original run IDs must retain their canonical UUID identity")
        owner = by_id.get(run["result_run_id"]) if run["result_run_id"] else run
        if (owner is None or owner["period_month"] != run["period_month"]
                or owner["schema_version"] != run["schema_version"]
                or (run["result_run_id"] and (owner["result_run_id"] or owner is run))):
            raise MigrationError("Original result ownership is not supported by the existing contract")
        available = manifest["payloads"][owner["run_id"]]["flights"]["rows"]
        if run["status"] == "published" and (not available or run["payload_deleted_at"] or owner["payload_deleted_at"]):
            raise MigrationError("Original published metadata does not have an available payload")
    return runs, by_id


def copy_source(source_db, directory, manifest):
    runs, by_id = _run_records(directory, manifest)
    existing = write.execute(source_db, "SELECT run_id,legacy_metadata FROM source_runs")
    if existing:
        required = {row[0]: row[1] for row in existing if row[0] in by_id}
        if set(required) != set(by_id):
            raise MigrationError("Source target does not contain this whole migration")
        for packed in required.values():
            if source.decode_legacy_metadata(packed).get("migration_id") != manifest["id"]:
                raise MigrationError("Source target belongs to another migration")
        return
    for run in runs:
        owner = by_id[run["result_run_id"]] if run["result_run_id"] else run
        available = manifest["payloads"][owner["run_id"]]["flights"]["rows"]
        available = available if not run["payload_deleted_at"] and not owner["payload_deleted_at"] else 0
        if available:
            state, count, error = "completed", available, None
        elif run["status"] == "failed" and run["error_message"] is not None and run["record_count"] == 0:
            state, count, error = "failed", 0, run["error_message"]
        else:
            state, count, error = "metadata_only", run["record_count"], run["error_message"]
        packed_run = source.encode_run_metadata(tuple(run[name] for name in source.RUN_METADATA_COLUMNS))
        envelope = {"format": "cqrs-legacy-source-v1", "migration_id": manifest["id"], "run": packed_run,
                    "payload_owner_run_id": owner["run_id"] if available else None,
                    "expected_payloads": manifest["payloads"][owner["run_id"]]}
        write.execute(source_db, """INSERT INTO source_runs
            (run_id,period_month,source,status,started_at,finished_at,error_message,record_count,
             delivered_at,legacy_metadata,delivery_metadata)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (run["run_id"], run["period_month"], run["source"], state, run["started_at"], run["finished_at"],
             error, count, run["published_at"], json.dumps(envelope, separators=(",", ":")),
             json.dumps(packed_run, separators=(",", ":"))))
    columns = manifest["tables"]["flights"]["columns"]
    position = {name: columns.index(name) for name in ("run_id", "row_no", "record_payload")}
    _insert(source_db, "source_records", ("run_id", "row_no", "payload"),
            ((row[position["run_id"]], row[position["row_no"]], row[position["record_payload"]])
             for row in snapshot_rows(directory, manifest, "flights")))
    source_db.commit()


def copy_dashboard(dashboard, directory, manifest):
    existing = write.execute(dashboard, "SELECT COUNT(*) FROM runs")[0][0]
    if existing:
        verify_dashboard(dashboard, directory, manifest)
        return
    run_columns = manifest["tables"]["runs"]["columns"]
    insert_columns = manifest["tables"]["runs"]["insert_columns"]
    positions = [run_columns.index(name) for name in insert_columns]
    references = []
    records = []
    for row in snapshot_rows(directory, manifest, "runs"):
        values = [row[index] for index in positions]
        owner_index = insert_columns.index("result_run_id")
        if values[owner_index]:
            references.append((values[owner_index], values[0]))
            values[owner_index] = None
        records.append(tuple(values))
    _insert(dashboard, "runs", insert_columns, records)
    for owner, identity in references:
        write.execute(dashboard, "UPDATE runs SET result_run_id=%s WHERE run_id=%s", (owner, identity))
    for table in DASHBOARD_TABLES[1:]:
        columns = manifest["tables"][table]["insert_columns"]
        keep = [index for index, name in enumerate(columns) if name != "record_payload"]
        target_columns = [columns[index] for index in keep]
        _insert(dashboard, table, target_columns,
                (tuple(row[index] for index in keep) for row in snapshot_rows(directory, manifest, table)))
    verify_dashboard(dashboard, directory, manifest)


def verify_dashboard(dashboard, directory, manifest):
    for table in DASHBOARD_TABLES:
        columns = [name for name in manifest["tables"][table]["columns"] if name != "record_payload"]
        expected_digest = hashlib.sha256()
        count = 0
        original_columns = manifest["tables"][table]["columns"]
        positions = [original_columns.index(name) for name in columns]
        for row in snapshot_rows(directory, manifest, table):
            expected_digest.update(canonical_row(columns, [row[index] for index in positions], JSON_COLUMNS[table]) + b"\n")
            count += 1
        observed = _digest_table(dashboard, table, columns, JSON_COLUMNS[table])
        if observed != {"rows": count, "sha256": expected_digest.hexdigest()}:
            raise MigrationError("Dashboard values differ from the original snapshot: " + table)


def seed_checkpoints(source_db, dashboard):
    registry = write.execute(source_db, f"SELECT {source.RUN_COLUMNS} FROM source_runs ORDER BY ingest_sequence")
    for row in registry:
        meta = source._metadata(row)
        legacy = meta["legacy_metadata"]
        if legacy is None:
            raise MigrationError("Native intake cannot be mixed into an initial migration")
        run = legacy["run"]
        state = run["status"]
        _insert(dashboard, "builder_checkpoints",
                ("run_id", "period_month", "source", "source_status", "source_started_at", "source_finished_at",
                 "source_record_count", "source_sequence", "build_status", "attempts", "last_error", "migration_snapshot_id"),
                [(row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[8], state, 0, run["error_message"], legacy["migration_id"])])


def restore_history(dashboard, *, connect=connection.connect):
    """Rebuild an empty read model from DB1 only, preserving known run metadata.

    All metadata and payloads commit together. Legacy payload hashes are checked
    against the original stored results before any restored version is exposed.
    """
    if any(write.execute(dashboard, f"SELECT 1 FROM {table} LIMIT 1") for table in DASHBOARD_TABLES):
        raise MigrationError("An unverified nonempty dashboard cannot be overwritten during recovery")
    source_db = connect("source_read")
    try:
        source_db.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        registry_rows = write.execute(source_db, f"SELECT {source.RUN_COLUMNS} FROM source_runs ORDER BY ingest_sequence")
        registry = {row[0]: source._metadata(row) for row in registry_rows}
        known = {}
        for identity, meta in registry.items():
            packed = meta["delivery_metadata"]
            if packed is None and meta["legacy_metadata"] is not None:
                packed = meta["legacy_metadata"]["run"]
            if packed is not None:
                values = source.restore_run_metadata(packed)
                if values[0] != identity:
                    raise MigrationError("Restored execution metadata identifies another source run")
                known[identity] = values
        records = []
        references = []
        for identity, values in known.items():
            item = list(values)
            if item[13] is not None:
                references.append((item[13], identity))
                item[13] = None
            records.append(tuple(item))
        _insert(dashboard, "runs", source.RUN_METADATA_COLUMNS, records)
        for owner, identity in references:
            write.execute(dashboard, "UPDATE runs SET result_run_id=%s WHERE run_id=%s", (owner, identity))

        from ingest import file_loader
        from pipeline import reports, rows
        for identity, values in known.items():
            if values[3] not in ("published", "superseded") or values[13] is not None or values[14] is not None:
                continue
            if values[10] != config.SCHEMA_VERSI:
                raise MigrationError("Recovery requires the original supported result-format version")
            meta = registry[identity]
            owner = source.payload_owner(meta, registry.get)
            raw = source._read_payloads(source_db, owner, meta["record_count"])
            frame = file_loader.normalize(raw)
            del raw
            file_loader.periksa_siap_diperiksa(frame)
            write.validate_month(frame, values[1])
            checked = rows.build(frame, preserve_airline_codes=(meta["legacy_metadata"] is not None))
            report = reports.build(checked)
            flights_data, _, _, summaries_data = write.payloads(
                checked, report, identity, include_source=False, include_detail_tables=False
            )
            for table, data in (("flights", flights_data), ("summaries", summaries_data)):
                columns = [row[0] for row in _columns(dashboard, table) if "GENERATED" not in row[5]]
                _insert(dashboard, table, columns, data)
                if write.execute(dashboard, f"SELECT COUNT(*) FROM `{table}` WHERE run_id=%s", (identity,))[0][0] != len(data):
                    raise MigrationError("Restored payload count mismatch: " + table)
            legacy = meta["legacy_metadata"]
            if legacy is not None:
                expected = legacy["expected_payloads"]
                for table in DASHBOARD_TABLES[1:]:
                    columns = [row[0] for row in _columns(dashboard, table)]
                    actual = _digest_table(dashboard, table, columns, JSON_COLUMNS[table],
                                           "WHERE run_id=%s", (identity,))
                    wanted = expected[table]
                    if actual != wanted:
                        raise MigrationError("Original result cannot be reproduced exactly from its retained source: " + table)
        for row in registry_rows:
            meta = registry[row[0]]
            state = known[row[0]][3] if row[0] in known else (
                "failed" if row[3] == "failed" else "superseded" if row[9] is not None or row[3] == "metadata_only"
                else "pending" if row[3] == "completed" else "waiting")
            snapshot_id = meta["legacy_metadata"]["migration_id"] if meta["legacy_metadata"] is not None else None
            write.execute(dashboard, """INSERT INTO builder_checkpoints
                (run_id,period_month,source,source_status,source_started_at,source_finished_at,source_record_count,
                 source_sequence,build_status,attempts,last_error,migration_snapshot_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s)""",
                (row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[8], state, meta["error"], snapshot_id))
        dashboard.commit()
    except BaseException:
        dashboard.rollback()
        raise
    finally:
        source_db.close()


def verify_source(source_db, directory, manifest):
    original_columns = manifest["tables"]["flights"]["columns"]
    positions = [original_columns.index(name) for name in ("run_id", "row_no", "record_payload")]
    digest = hashlib.sha256()
    count = 0
    columns = ("run_id", "row_no", "payload")
    for row in snapshot_rows(directory, manifest, "flights"):
        digest.update(canonical_row(columns, [row[index] for index in positions], {"payload"}) + b"\n")
        count += 1
    actual = hashlib.sha256()
    seen = 0
    with source_db.cursor(buffered=False) as cursor:
        cursor.execute("SELECT run_id,row_no,payload FROM source_records ORDER BY run_id,row_no")
        for row in cursor:
            actual.update(canonical_row(columns, row, {"payload"}) + b"\n")
            seen += 1
    if seen != count or actual.hexdigest() != digest.hexdigest():
        raise MigrationError("Source payload differs from the original stored source")


def migrate(directory, *, connect=connection.connect, fault=None):
    original = connect("legacy")
    source_db = connect("source")
    dashboard = connect("dashboard_writer")
    try:
        identities = (_identity(original), _identity(source_db), _identity(dashboard))
        if len(set(identities)) != 3:
            raise MigrationError("Original, source and dashboard targets must be distinct databases")
        manifest_path = directory / "manifest.json"
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else capture(original, directory)
        if manifest.get("format") != "cqrs-migration-v1":
            raise MigrationError("Unknown migration snapshot format")
        initialize_empty(source_db, ("source_schema.sql",))
        initialize_empty(dashboard, ("dashboard_schema.sql", "builder_schema.sql"))
        with write.worker_lock(source_db), write.worker_lock(dashboard):
            copy_source(source_db, directory, manifest)
            verify_source(source_db, directory, manifest)
            if fault:
                fault("source_committed")
            copy_dashboard(dashboard, directory, manifest)
            if not write.execute(dashboard, "SELECT 1 FROM builder_checkpoints LIMIT 1"):
                seed_checkpoints(source_db, dashboard)
            verify_dashboard(dashboard, directory, manifest)
            dashboard.commit()
        receipt = {"snapshot_id": manifest["id"], "verified": True,
                   "original_read_only": True, "run_rows": manifest["tables"]["runs"]["rows"],
                   "flight_rows": manifest["tables"]["flights"]["rows"], "targets": [list(item) for item in identities[1:]]}
        _save(directory / "verification.json", receipt)
        return receipt
    except BaseException:
        source_db.rollback()
        dashboard.rollback()
        raise
    finally:
        original.close()
        source_db.close()
        dashboard.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(migrate(args.output.resolve()), indent=2))


if __name__ == "__main__":
    main()
