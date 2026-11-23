"""Real-MySQL migration/rebuild checks, including old aliases and tombstones."""

import os
from datetime import date
from uuid import uuid4

import builder
import pytest
from db import connection, read, source, write
from db import cqrs_migration as migration
from pipeline import reports, rows


def test_migration_resume_aliases_history_and_source_only_rebuild(monkeypatch, tmp_path, flight_records, make_frame,
                                                               request):
    if os.environ.get("CQRS_MYSQL_INTEGRATION") != "1":
        pytest.skip("Opt-in CQRS_MYSQL_INTEGRATION=1 and MYSQL_INTEGRATION=1")
    scratch_mysql = request.getfixturevalue("scratch_mysql")
    original_server = scratch_mysql("original")
    source_server = scratch_mysql("source")
    dashboard_server = scratch_mysql("dashboard")
    names = {role: "airline_stage1_" + role for role in ("original", "source", "result", "rebuild")}
    original_server.create(names["original"], [])
    source_server.create(names["source"], [])
    dashboard_server.create(names["result"], [])
    dashboard_server.create(names["rebuild"], [])
    result_name = names["result"]

    def connect(role="legacy"):
        if role == "legacy":
            return original_server.session(names["original"])
        if role in ("source", "source_read"):
            return source_server.session(names["source"])
        return dashboard_server.session(result_name)
    original = connect()
    try:
        migration.initialize_empty(original, ("schema.sql",))
        checked = rows.build(make_frame(flight_records))
        report = reports.build(checked)
        with write.worker_lock(original):
            first = write.start_run(original, date(2026, 8, 1), "hubnet")
            write.publish(original, first, checked, report)
            owner = write.start_run(original, date(2026, 8, 1), "hubnet")
            write.set_run_digests(original, owner, b"i" * 32, b"p" * 32)
            write.publish(original, owner, checked, report)
            # Only the fixture invokes the documented old alias mechanism;
            # active Stage 1 ingestion never reuses an earlier result.
            alias = write.start_run(original, date(2026, 8, 1), "legacy-alias")
            write.set_run_digests(original, alias, b"i" * 32, b"p" * 32)
            write.publish_reference(original, alias, owner)
    finally:
        original.close()
    directory = tmp_path / "snapshot"
    def interrupted(phase):
        assert phase == "source_committed"
        raise ConnectionError("injected interruption after DB1 commit")
    with pytest.raises(ConnectionError, match="injected"):
        migration.migrate(directory, connect=connect, fault=interrupted)
    # Recovery is automatic in the builder and uses DB1, not the old DB or file.
    assert builder.run_once(connect=connect) is None
    receipt = migration.migrate(directory, connect=connect)
    assert receipt["verified"] and receipt["run_rows"] == 3
    assert receipt["flight_rows"] == len(flight_records)
    assert migration.migrate(directory, connect=connect) == receipt
    monkeypatch.setattr(connection, "split_enabled", lambda: True)
    monkeypatch.setattr(connection, "connect", connect)
    assert read.overview("2026-08", alias)["kpis"] == report["kpis"]
    assert read.overview("2026-08", owner)["kpis"] == report["kpis"]
    with pytest.raises(read.ReplacedReport):
        read.overview("2026-08", first)
    assert source.get_completed(alias, connect=connect)[1]
    assert source.reconcile_deliveries(connect=connect)["retired"] == 0
    original_time = read.overview("2026-08", alias)["meta"]["published_at"]
    # A new input does full checking, supersedes both old owner and alias,
    # and lets ingest control retire only the old source payloads.
    latest = str(uuid4())
    source.ingest(flight_records, date(2026, 8, 1), "hubnet", latest, connect=connect)
    assert builder.run_once(connect=connect) == latest
    source.reconcile_deliveries(connect=connect)
    assert source.get_completed(owner, connect=connect) is None
    with pytest.raises(read.ReplacedReport):
        read.overview("2026-08", alias)
    expected_meta = read.overview("2026-08", latest)["meta"]
    result = connect("dashboard_writer")
    try:
        assert {row[0] for row in write.execute(result, "SHOW TABLES")} == {
            "runs", "flights", "summaries", "builder_checkpoints"
        }
        expected_runs = write.execute(result, "SELECT * FROM runs ORDER BY started_at,run_id")
    finally:
        result.close()
    # Rebuild an empty DB2 automatically from DB1 after model loss.
    result_name = names["rebuild"]
    target = connect("dashboard_writer")
    try:
        migration.initialize_empty(target, ("dashboard_schema.sql", "builder_schema.sql"))
    finally:
        target.close()
    assert builder.run_once(connect=connect) is None
    assert read.overview("2026-08", latest)["meta"] == expected_meta
    assert read.overview("2026-08", latest)["kpis"] == report["kpis"]
    rebuilt = connect("dashboard_writer")
    try:
        assert {row[0] for row in write.execute(rebuilt, "SHOW TABLES")} == {
            "runs", "flights", "summaries", "builder_checkpoints"
        }
        assert write.execute(rebuilt, "SELECT * FROM runs ORDER BY started_at,run_id") == expected_runs
    finally:
        rebuilt.close()
    assert original_time is not None
