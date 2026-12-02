"""Opt-in correctness check on two disposable MySQL processes."""

import json
from datetime import date
from pathlib import Path
from uuid import uuid4

import builder
import mysql.connector
import pytest
from store import connection, read, source, write
from ingest.normalizer import SourceError
from checker import reports, rows


def _ingest(records, month, src, run_id, connect):
    return source.ingest_from_loader(lambda: records, month, src, run_id, connect=connect)


def test_real_source_builder_recovery_and_coalescing(monkeypatch, flight_records, make_frame, scratch_mysql):
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "store" / "sql"
    source_db = scratch_mysql.create("source", [schema_dir / "split" / "db1_source.sql"])
    result_db = scratch_mysql.create("result", [schema_dir / "split" / "db2_dashboard.sql", schema_dir / "split" / "db2_builder.sql"])

    def connect(role):
        return scratch_mysql.session(source_db if role in ("source", "source_read") else result_db)

    identities = [str(uuid4()) for _ in range(4)]
    month = date(2026, 8, 1)
    def source_only(role):
        assert role == "source", "ingest attempted to contact dashboard"
        return connect(role)
    for identity in identities[:3]:
        outcome = _ingest(flight_records, month, "hubnet", identity, connect=source_only)
        assert outcome["status"] == "completed"
        assert outcome["ingest_sequence"] > 0
    assert builder.run_once(connect=connect) == identities[2]
    monkeypatch.setattr(connection, "connect", connect)
    result = read.overview("2026-08", identities[2])
    checked = rows.build(make_frame(flight_records))
    expected = reports.build(checked)
    assert result["kpis"] == expected["kpis"]
    assert result["metrics"] == expected["metrics"]
    summary = read.summary_report(("global", "day", "airline", "day_airline"), "2026-08", identities[2])
    for key in ("kpis", "metrics", "daily", "daily_by_airline", "scorecard"):
        assert summary[key] == expected[key]
    for mark, count in ((None, 5), ("lengkap", 4), ("tidak-lengkap", 1),
                        ("valid", 1), ("tidak-sesuai", 1), ("warning", 1)):
        page = read.findings(mark=mark, limit=1, month="2026-08", run_id=identities[2])
        assert page["total"] == count and len(page["rows"]) == 1
    matches = read.findings(airline="ZX", q="zx300", from_date="2026-08-02", to_date="2026-08-02", month="2026-08", run_id=identities[2])
    assert matches["total"] == 2
    assert all(row["airline"] == "ZX" and "ZX300" in row["title"] for row in matches["rows"])
    assert read.findings(q="cGk-SiN", month="2026-08", run_id=identities[2])["total"] >= 1
    assert read.findings(q="%", month="2026-08", run_id=identities[2])["total"] == 0
    paged = [
        row
        for offset in (0, 2, 4)
        for row in read.findings(offset=offset, limit=2, month="2026-08", run_id=identities[2], view="technical")["rows"]
    ]
    expected_findings = sorted(
        (row for row, flagged in zip(expected["display_rows"], checked.flags["IS_FINDING"]) if flagged),
        key=lambda row: (row["flt_date"], row["teknis"]["id"]),
    )
    assert [{k: v for k, v in row.items() if k != "row_no"} for row in paged] == expected_findings
    brief = read.findings(month="2026-08", run_id=identities[2])["rows"][0]
    assert "teknis" not in brief and "anggota" not in brief.get("dup", {})
    assert read.flight(brief["row_no"], "2026-08", identities[2])["teknis"]
    assert read.summary_report(("day_airline",), "2026-08", identities[2], "ZY")["daily_by_airline"] == [
        r for r in expected["daily_by_airline"] if r["airline"] == "ZY"
    ]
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
    src_session = connect("source_read")
    try:
        for identity in identities[:2]:
            retired = source.get_run(identity, connect=source_only)
            assert retired["status"] == "completed"
            assert retired["payload_deleted_at"] and retired["replaced_by_run_id"] == identities[2]
            assert write.execute(src_session, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (identity,))[0][0] == 0
        assert source.read_payloads(src_session, identities[2], len(flight_records)) == flight_records
    finally:
        src_session.close()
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

    # A crashed, unfinished build must not remain publicly running forever
    # when recovery coalesces it into a newer completed input.
    interrupted_id, newest_id = str(uuid4()), str(uuid4())
    _ingest(flight_records, month, "hubnet", interrupted_id, connect=source_only)
    with monkeypatch.context() as context:
        def interrupt_build(*args):
            raise mysql.connector.InterfaceError("interrupted build", errno=2013)
        context.setattr(builder, "_build", interrupt_build)
        with pytest.raises(mysql.connector.InterfaceError):
            builder.run_once(connect=connect)
    _ingest(flight_records, month, "hubnet", newest_id, connect=source_only)
    assert builder.run_once(connect=connect) == newest_id
    assert read.run_status(run_id=interrupted_id)["status"] == "superseded"
    with pytest.raises(read.ReplacedReport):
        read.overview("2026-08", interrupted_id)

    # A reader holding a REPEATABLE READ snapshot finishes reading old rows even after replacement.
    reader = read._connect()
    try:
        assert read._select_run(reader, "2026-08", newest_id)["run_id"] == newest_id
        _ingest(flight_records, month, "hubnet", identities[3], connect=source_only)
        assert builder.run_once(connect=connect) == identities[3]
        with reader.cursor() as q:
            q.execute("SELECT COUNT(*) FROM flights WHERE run_id=%s", (newest_id,))
            assert q.fetchone()[0] == len(flight_records)
    finally:
        reader.close()
    with pytest.raises(read.ReplacedReport):
        read.overview("2026-08", newest_id)
    assert read.overview("2026-08", identities[3])["kpis"] == expected["kpis"]

    # Source outage cannot affect dashboard reads: the API only uses the read role.
    def dashboard_only(role):
        assert role == "read", "dashboard attempted a source connection"
        return connect(role)
    monkeypatch.setattr(connection, "connect", dashboard_only)
    assert read.overview("2026-08", identities[3])["kpis"] == expected["kpis"]

    # New source ingestion still succeeds when every dashboard connection fails.
    outage_id = str(uuid4())
    _ingest(flight_records, month, "hubnet", outage_id, connect=source_only)
    def unavailable_dashboard(role):
        if role == "dashboard_writer":
            raise mysql.connector.InterfaceError("simulated outage", errno=2003)
        return connect(role)
    with pytest.raises(mysql.connector.InterfaceError):
        builder.run_once(connect=unavailable_dashboard)
    assert builder.run_once(connect=connect) == outage_id
    monkeypatch.setattr(connection, "connect", connect)
    with pytest.raises(read.ReplacedReport):
        read.overview("2026-08", identities[3])
    assert read.overview("2026-08", outage_id)["kpis"] == expected["kpis"]

    # A lost publication acknowledgement must reconcile the committed version,
    # rather than recompute or overwrite it on the next attempt.
    uncertain_id = str(uuid4())
    _ingest(flight_records, month, "hubnet", uncertain_id, connect=source_only)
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
    with pytest.raises(SourceError):
        _ingest([{"id": "bad"}], month, "hubnet", broken_id, connect=source_only)
    failed = source.get_run(broken_id, connect=source_only)
    assert failed["status"] == "failed" and failed["error"]
    assert builder.run_once(connect=connect) is None
    assert read.run_status(run_id=broken_id)["error"] == "SourceError"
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
            _ingest(flight_records, month, "hubnet", partial_id, connect=source_only)
    assert source.get_run(partial_id, connect=source_only)["status"] == "failed"
    session = connect("source")
    try:
        assert write.execute(session, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (partial_id,))[0][0] == 0
    finally:
        session.close()


def test_rebuild_empty_dashboard_from_source_alone(monkeypatch, flight_records, scratch_mysql):
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "store" / "sql" / "split"
    source_db = scratch_mysql.create("source", [schema_dir / "db1_source.sql"])
    result_db = scratch_mysql.create("result", [schema_dir / "db2_dashboard.sql", schema_dir / "db2_builder.sql"])
    rebuild_db = scratch_mysql.create("rebuild", [schema_dir / "db2_dashboard.sql", schema_dir / "db2_builder.sql"])
    target_db = result_db

    def connect(role):
        return scratch_mysql.session(source_db if role in ("source", "source_read") else target_db)

    run_id = str(uuid4())
    _ingest(flight_records, date(2026, 8, 1), "hubnet", run_id, connect=connect)
    assert builder.run_once(connect=connect) == run_id
    source.reconcile_deliveries(connect=connect)
    monkeypatch.setattr(connection, "connect", connect)
    expected_overview = read.overview("2026-08", run_id)
    result = connect("dashboard_writer")
    try:
        expected_runs = write.execute(result, "SELECT * FROM runs ORDER BY started_at,run_id")
    finally:
        result.close()

    # Empty dashboard must rebuild automatically from DB1 alone.
    target_db = rebuild_db
    assert builder.run_once(connect=connect) is None
    rebuilt_overview = read.overview("2026-08", run_id)
    assert rebuilt_overview["meta"] == expected_overview["meta"]
    assert rebuilt_overview["kpis"] == expected_overview["kpis"]
    rebuilt = connect("dashboard_writer")
    try:
        assert write.execute(rebuilt, "SELECT * FROM runs ORDER BY started_at,run_id") == expected_runs
    finally:
        rebuilt.close()


def test_read_pool_reuses_connection_and_preserves_utc(monkeypatch, scratch_mysql):
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "store" / "sql" / "split"
    result_db = scratch_mysql.create("pool", [schema_dir / "db2_dashboard.sql"])
    monkeypatch.setenv("DASHBOARD_DB_HOST", scratch_mysql.host)
    monkeypatch.setenv("DASHBOARD_DB_PORT", str(scratch_mysql.port))
    monkeypatch.setenv("DASHBOARD_DB_USER", scratch_mysql.user)
    monkeypatch.setenv("DASHBOARD_DB_PASSWORD", scratch_mysql.password)
    monkeypatch.setenv("DASHBOARD_DB_DATABASE", result_db)
    monkeypatch.setenv("DASHBOARD_DB_POOL_SIZE", "2")
    connection.reset_read_pools()

    seen_ids = []
    try:
        for _ in range(3):
            with read._read_session() as conn:
                conn_id, tz = write.execute(conn, "SELECT CONNECTION_ID(), @@session.time_zone")[0]
                seen_ids.append(conn_id)
                assert tz == "+00:00"
        assert len(set(seen_ids)) < len(seen_ids)
    finally:
        connection.reset_read_pools()
