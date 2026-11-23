"""Opt-in correctness check on two disposable MySQL processes."""

import json
import os
from datetime import date
from pathlib import Path
from uuid import uuid4

import builder
import mysql.connector
import pytest
from db import connection, read, source, write
from ingest.file_loader import SumberError
from pipeline import reports, rows


def test_real_source_builder_recovery_and_coalescing(monkeypatch, flight_records, make_frame, request):
    if os.environ.get("CQRS_MYSQL_INTEGRATION") != "1":
        pytest.skip("Opt-in CQRS_MYSQL_INTEGRATION=1 and MYSQL_INTEGRATION=1")
    scratch_mysql = request.getfixturevalue("scratch_mysql")
    source_server = scratch_mysql("source")
    dashboard_server = scratch_mysql("dashboard")
    source_db, result_db = "airline_stage1_source", "airline_stage1_result"
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "db"
    source_server.create(source_db, [schema_dir / "source_schema.sql"])
    dashboard_server.create(result_db, [schema_dir / "dashboard_schema.sql", schema_dir / "builder_schema.sql"])

    def connect(role="legacy"):
        if role in ("source", "source_read"):
            return source_server.session(source_db)
        return dashboard_server.session(result_db)

    identities = [str(uuid4()) for _ in range(4)]
    month = date(2026, 8, 1)
    def source_only(role):
        assert role == "source", "ingest attempted to contact dashboard"
        return connect(role)
    for identity in identities[:3]:
        outcome = source.ingest(flight_records, month, "hubnet", identity, connect=source_only)
        assert outcome["status"] == "completed"
        assert outcome["ingest_sequence"] > 0
    assert builder.run_once(connect=connect) == identities[2]
    monkeypatch.setattr(connection, "split_enabled", lambda: True)
    monkeypatch.setattr(connection, "connect", connect)
    result = read.overview("2026-08", identities[2])
    checked = rows.build(make_frame(flight_records))
    expected = reports.build(checked)
    assert result["kpis"] == expected["kpis"]
    assert result["metrics"] == expected["metrics"]
    for stored in write.payloads(checked, expected, identities[2])[0]:
        actual = read.flight(stored[1], "2026-08", identities[2])
        assert {key: value for key, value in actual.items() if key not in ("meta", "row_no")} == json.loads(stored[-1])
    for identity in identities[:2]:
        assert read.run_status(run_id=identity)["status"] == "superseded"
        with pytest.raises(read.ReplacedReport):
            read.overview("2026-08", identity)
    assert builder.run_once(connect=connect) is None
    # Publication, not ingestion alone, permits the original same-month
    # replacement policy. The ingest service acknowledges it automatically.
    receipt = source.reconcile_deliveries(connect=connect)
    assert receipt["retired"] == 2
    for identity in identities[:2]:
        retired = source.get_run(identity, connect=source_only)
        assert retired["status"] == "completed"
        assert retired["payload_deleted_at"] and retired["replaced_by_run_id"] == identities[2]
        assert source.get_completed(identity, connect=source_only) is None
    assert source.reconcile_deliveries(connect=connect) == {"acknowledged": 0, "retired": 0}
    session = connect("dashboard_writer")
    try:
        assert {row[0] for row in write.execute(session, "SHOW TABLES")} == {
            "runs", "flights", "summaries", "builder_checkpoints"
        }
        assert "record_payload" not in {row[0] for row in write.execute(session, "SHOW COLUMNS FROM flights")}
        assert write.execute(session, "SELECT COUNT(*) FROM runs WHERE status='published'")[0][0] == 1
        assert write.execute(session, "SELECT COUNT(*) FROM flights")[0][0] == len(flight_records)
    finally:
        session.close()
    assert source.get_completed(identities[2], connect=source_only)[1] == flight_records

    # A crashed, unfinished build must not remain publicly running forever
    # when recovery coalesces it into a newer completed input.
    interrupted_id, newest_id = str(uuid4()), str(uuid4())
    source.ingest(flight_records, month, "hubnet", interrupted_id, connect=source_only)
    with monkeypatch.context() as context:
        def interrupt_build(*args):
            raise mysql.connector.InterfaceError("interrupted build", errno=2013)
        context.setattr(builder, "_build", interrupt_build)
        with pytest.raises(mysql.connector.InterfaceError):
            builder.run_once(connect=connect)
    source.ingest(flight_records, month, "hubnet", newest_id, connect=source_only)
    assert builder.run_once(connect=connect) == newest_id
    assert read.run_status(run_id=interrupted_id)["status"] == "superseded"
    with pytest.raises(read.ReplacedReport):
        read.overview("2026-08", interrupted_id)

    # Source outage cannot affect dashboard reads: the API only uses the read role.
    def dashboard_only(role="legacy"):
        assert role == "read", "dashboard attempted a source connection"
        return connect(role)
    monkeypatch.setattr(connection, "connect", dashboard_only)
    assert read.overview("2026-08", newest_id)["kpis"] == expected["kpis"]

    # New source ingestion still succeeds when every dashboard connection fails.
    source.ingest(flight_records, month, "hubnet", identities[3], connect=source_only)
    def unavailable_dashboard(role):
        if role == "dashboard_writer":
            raise mysql.connector.InterfaceError("simulated outage", errno=2003)
        return connect(role)
    with pytest.raises(mysql.connector.InterfaceError):
        builder.run_once(connect=unavailable_dashboard)
    assert builder.run_once(connect=connect) == identities[3]
    monkeypatch.setattr(connection, "connect", connect)
    with pytest.raises(read.ReplacedReport):
        read.overview("2026-08", identities[2])
    assert read.overview("2026-08", identities[3])["kpis"] == expected["kpis"]

    # A lost publication acknowledgement must reconcile the committed version,
    # rather than recompute or overwrite it on the next attempt.
    uncertain_id = str(uuid4())
    source.ingest(flight_records, month, "hubnet", uncertain_id, connect=source_only)
    original_publish = write.publish
    def lost_ack(*args, **kwargs):
        original_publish(*args, **kwargs)
        raise mysql.connector.InterfaceError("lost commit acknowledgement", errno=2013)
    with monkeypatch.context() as context:
        context.setattr(write, "publish", lost_ack)
        with pytest.raises(mysql.connector.InterfaceError):
            builder.run_once(connect=connect)
    with monkeypatch.context() as context:
        def forbid_rebuild(*args):
            raise AssertionError("committed result was recomputed")
        context.setattr(builder, "_build", forbid_rebuild)
        assert builder.run_once(connect=connect) == uncertain_id
    assert read.overview("2026-08", uncertain_id)["kpis"] == expected["kpis"]

    # Validation failure exposes no partial source payload and preserves last result.
    broken_id = str(uuid4())
    with pytest.raises(SumberError):
        source.ingest([{"id": "bad"}], month, "hubnet", broken_id, connect=source_only)
    failed = source.get_run(broken_id, connect=source_only)
    assert failed["status"] == "failed" and failed["error"]
    assert builder.run_once(connect=connect) is None
    assert read.run_status(run_id=broken_id)["error"] == "SumberError"
    assert read.overview("2026-08", uncertain_id)["kpis"] == expected["kpis"]

    # Failed source writes expose neither payload nor a completed hand-off.
    partial_id = str(uuid4())
    original_execute = write.execute
    def broken_insert(conn, sql, params=(), many=False):
        if sql.startswith("INSERT INTO source_records"):
            original_execute(conn, sql, params, many)
            raise RuntimeError("injected source write failure")
        return original_execute(conn, sql, params, many)
    with monkeypatch.context() as context:
        context.setattr(write, "execute", broken_insert)
        with pytest.raises(RuntimeError, match="injected"):
            source.ingest(flight_records, month, "hubnet", partial_id, connect=source_only)
    assert source.get_run(partial_id, connect=source_only)["status"] == "failed"
    session = connect("source")
    try:
        assert write.execute(session, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (partial_id,))[0][0] == 0
    finally:
        session.close()


def test_publish_without_detail_tables_replaces_month_on_legacy_db2_schema(
    flight_records, make_frame, request, tmp_path
):
    if os.environ.get("CQRS_MYSQL_INTEGRATION") != "1":
        pytest.skip("Opt-in CQRS_MYSQL_INTEGRATION=1 and MYSQL_INTEGRATION=1")
    scratch_mysql = request.getfixturevalue("scratch_mysql")
    server = scratch_mysql("legacy-db2")
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "db"
    stage1_sql = (schema_dir / "schema.sql").read_text(encoding="utf-8").replace(
        "\n    record_payload JSON NOT NULL,", ""
    )
    assert "record_payload" not in stage1_sql
    stage1_schema = tmp_path / "stage1_dashboard_schema.sql"
    stage1_schema.write_text(stage1_sql, encoding="utf-8")
    db_name = "airline_stage1_legacy_db2"
    server.create(db_name, [stage1_schema, schema_dir / "builder_schema.sql"])

    checked = rows.build(make_frame(flight_records))
    report = reports.build(checked)
    month = date(2026, 8, 1)
    first_id, second_id = str(uuid4()), str(uuid4())
    conn = server.session(db_name)
    try:
        with write.worker_lock(conn):
            write.start_run(conn, month, "hubnet", first_id)
            write.publish(conn, first_id, checked, report, include_source=False, include_detail_tables=True)
            assert write.execute(conn, "SELECT COUNT(*) FROM flags WHERE run_id=%s", (first_id,))[0][0] > 0
            assert write.execute(conn, "SELECT COUNT(*) FROM nationality_entries WHERE run_id=%s", (first_id,))[0][0] > 0
            write.start_run(conn, month, "hubnet", second_id)
            write.publish(conn, second_id, checked, report, include_source=False, include_detail_tables=False)
        assert write.execute(conn, "SELECT COUNT(*) FROM runs WHERE run_id=%s AND status='published'", (second_id,))[0][0] == 1
        assert write.execute(conn, "SELECT COUNT(*) FROM flags WHERE run_id=%s", (first_id,))[0][0] == 0
        assert write.execute(conn, "SELECT COUNT(*) FROM nationality_entries WHERE run_id=%s", (first_id,))[0][0] == 0
        assert write.execute(conn, "SELECT COUNT(*) FROM flights WHERE run_id=%s", (first_id,))[0][0] == 0
        assert write.execute(conn, "SELECT COUNT(*) FROM flights WHERE run_id=%s", (second_id,))[0][0] == len(flight_records)
    finally:
        conn.close()
