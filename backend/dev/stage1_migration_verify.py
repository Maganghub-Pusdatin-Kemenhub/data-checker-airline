"""Verify migration and DB1-only recovery on disposable local targets."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import builder
from db import connection, write
from db import cqrs_migration as migration
from stage1_experiment import Server, save
from stage1_experiment import connect as scratch_connect
from stage1_telemetry import Monitor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--settings-file", type=Path, required=True)
    parser.add_argument("--mysql-bin", type=Path, default=Path(r"C:\Program Files\MySQL\MySQL Server 8.4\bin"))
    args = parser.parse_args()
    folder = args.directory.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    settings = json.loads(args.settings_file.read_text())
    servers = {}
    original_connect = connection.connect
    result_name = "airline_stage1_migrated"
    def connect(role="legacy"):
        if role == "legacy":
            return original_connect("legacy")
        if role in ("source", "source_read"):
            return scratch_connect(14370, "airline_stage1_source")
        return scratch_connect(14371, result_name)
    try:
        for role, port in (("source", 14370), ("dashboard", 14371)):
            server = Server(role, port, folder / ("mysql-" + role), args.mysql_bin, settings)
            servers[role] = server
            server.start()
        servers["source"].create("airline_stage1_source", [])
        servers["dashboard"].create(result_name, [])
        original = original_connect("legacy")
        try:
            manifest = migration.capture(original, folder / "snapshot")
        finally:
            original.close()
        print("Read-only original snapshot captured", flush=True)
        pids = {role: server.identity["server_pid"] for role, server in servers.items()}
        pids["verification"] = __import__("os").getpid()
        paths = {role: server.data for role, server in servers.items()}
        with Monitor(folder / "migration.jsonl", pids, paths) as monitor:
            receipt = migration.migrate(folder / "snapshot", connect=connect)
        receipt["telemetry_valid"] = monitor.summary["valid"]
        save(folder / "migration-result.json", receipt)
        print(json.dumps(receipt), flush=True)
        # Model loss is represented by a new empty schema, never by deleting data.
        result_name = "airline_stage1_rebuilt"
        servers["dashboard"].create(result_name, [migration.SCHEMAS / "dashboard_schema.sql",
                                                migration.SCHEMAS / "builder_schema.sql"])
        with Monitor(folder / "rebuild.jsonl", pids, paths) as rebuild_monitor:
            builder.run_once(connect=connect)
            rebuilt = connect("dashboard_writer")
            try:
                migration.verify_dashboard(rebuilt, folder / "snapshot", manifest)
                counts = {table: write.execute(rebuilt, f"SELECT COUNT(*) FROM {table}")[0][0]
                          for table in migration.DASHBOARD_TABLES}
            finally:
                rebuilt.close()
        result = {"all_original_typed_values_equal": True, "source_only_rebuild_equal": True,
                  "rebuild_telemetry_valid": rebuild_monitor.summary["valid"], "counts": counts,
                  "original_read_only": True, "topology": "independent local processes; same physical host"}
        save(folder / "verification.json", result)
        print(json.dumps(result), flush=True)
    finally:
        for server in servers.values():
            server.stop()
    if receipt["telemetry_valid"] and result["rebuild_telemetry_valid"]:
        for server in servers.values():
            server.discard_data()


if __name__ == "__main__":
    main()
