"""Opt-in correctness check on two disposable MySQL processes."""

from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest

import mysql.connector

from checker import reports, rules
import ingest
from store import db, read
import worker


def test_real_dual_db_single_pass_publish_prune_and_isolation(monkeypatch, flight_records, make_frame, scratch_mysql):
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "store" / "sql" / "split"
    source_db = scratch_mysql.create("source", [schema_dir / "db1_source.sql"])
    result_db = scratch_mysql.create("result", [schema_dir / "db2_dashboard.sql"])

    def connect(role):
        return scratch_mysql.session(source_db if role == "source" else result_db)

    month = date(2026, 8, 1)
    first_id, second_id = str(uuid4()), str(uuid4())

    # 1. Seed crashed leftover 'running' rows in both DB1 and DB2 to verify crash cleanup.
    crashed_id = str(uuid4())
    db1_seed = connect("source")
    db2_seed = connect("dashboard_writer")
    try:
        db.execute(
            db1_seed,
            "INSERT INTO source_runs (run_id,period_month,source,status,started_at,finished_at,record_count) "
            "VALUES (%s,%s,'hubnet','running',UTC_TIMESTAMP(6),NULL,0)",
            (crashed_id, month),
        )
        db1_seed.commit()
        db.execute(
            db2_seed,
            "INSERT INTO runs (run_id,period_month,source,status,started_at,finished_at,published_at,phase,progress_pct,schema_version,record_count) "
            "VALUES (%s,%s,'hubnet','running',UTC_TIMESTAMP(6),NULL,NULL,'Memulai',5,5,0)",
            (crashed_id, month),
        )
        db2_seed.commit()
    finally:
        db1_seed.close()
        db2_seed.close()

    # 2. First single-pass worker run recovers crashed rows, archives DB1, and publishes DB2.
    out1 = worker.run(month, lambda: flight_records, source="hubnet", connect=connect, run_id=first_id)
    assert out1["status"] == "published"

    monkeypatch.setattr(db, "connect", connect)
    assert read.run_status(run_id=crashed_id) == {
        "running": False, "pct": 5, "fase": "Gagal", "run_id": crashed_id,
        "error": "InterruptedRun", "status": "failed", "month": "2026-08", "result_available": False,
    }
    db1_check = connect("source")
    try:
        crashed_src = db.execute(db1_check, "SELECT status, error_message FROM source_runs WHERE run_id=%s", (crashed_id,))
        assert crashed_src == [("failed", "InterruptedRun")]
        assert db.execute(db1_check, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (first_id,))[0][0] == len(flight_records)
    finally:
        db1_check.close()

    # 3. Verify read queries match checker calculations exactly.
    checked = rules.build(make_frame(flight_records))
    expected = reports.build(checked)
    assert read.overview("2026-08", first_id)["kpis"] == expected["kpis"]
    assert read.overview("2026-08", first_id)["metrics"] == expected["metrics"]
    for mark, count in ((None, 5), ("lengkap", 4), ("tidak-lengkap", 1),
                        ("valid", 1), ("tidak-sesuai", 1), ("warning", 1)):
        page = read.findings(mark=mark, limit=1, month="2026-08", run_id=first_id)
        assert page["total"] == count and len(page["rows"]) == 1

    # 4. Second run supersedes DB2 run 1, prunes DB1 run 1 payloads, and keeps REPEATABLE READ snapshot isolated.
    reader = read._connect()
    try:
        assert read._select_run(reader, "2026-08", first_id)["run_id"] == first_id
        out2 = worker.run(month, lambda: flight_records, source="hubnet", connect=connect, run_id=second_id)
        assert out2["status"] == "published"
        with reader.cursor() as q:
            q.execute("SELECT COUNT(*) FROM flights WHERE run_id=%s", (first_id,))
            assert q.fetchone()[0] == len(flight_records)
    finally:
        reader.close()

    with pytest.raises(db.ReplacedReport):
        read.overview("2026-08", first_id)
    assert read.overview("2026-08", second_id)["kpis"] == expected["kpis"]

    db1_after = connect("source")
    try:
        assert db.execute(db1_after, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (first_id,))[0][0] == 0
        assert db.execute(db1_after, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (second_id,))[0][0] == len(flight_records)
        retired = db.execute(db1_after, "SELECT payload_deleted_at, replaced_by_run_id FROM source_runs WHERE run_id=%s", (first_id,))
        assert retired[0][0] is not None and retired[0][1] == second_id
    finally:
        db1_after.close()

    # 5. Overlap lock on DB1 rejects concurrent worker tick with WorkerBusy without touching DB2.
    holder = connect("source")
    lock_id = db.acquire_lock(holder)
    try:
        with pytest.raises(db.WorkerBusy):
            worker.run(month, lambda: flight_records, source="hubnet", connect=connect)
    finally:
        db.release_lock(holder, lock_id)
        holder.close()

    # 6. Validation failure leaves DB2 published state intact and marks failed run cleanly.
    bad_id = str(uuid4())
    with pytest.raises(ValueError):
        worker.run(month, lambda: [{"id": "bad"}], source="hubnet", connect=connect, run_id=bad_id)
    assert read.run_status(run_id=bad_id)["status"] == "failed"
    assert read.overview("2026-08")["meta"]["run_id"] == second_id

    # 7. Option B DB2 queue: least-privilege etl_control (SELECT, INSERT on runs) inserts 'queued' and worker completes it.
    ctl_user = f"itest_ctl_{uuid4().hex[:8]}"
    ctl_pass = "ItestCtlPass!1"
    admin_conn = scratch_mysql.session()
    try:
        db.execute(admin_conn, f"CREATE USER `{ctl_user}`@`%` IDENTIFIED BY %s", (ctl_pass,))
        db.execute(admin_conn, f"GRANT SELECT, INSERT ON `{result_db}`.runs TO `{ctl_user}`@`%`")
        admin_conn.commit()
    finally:
        admin_conn.close()

    def connect_with_restricted_control(role):
        if role == "etl_control":
            return mysql.connector.connect(
                host=scratch_mysql.host, port=scratch_mysql.port, user=ctl_user, password=ctl_pass,
                database=result_db, autocommit=False, connection_timeout=5,
                charset="utf8mb4", collation="utf8mb4_bin", time_zone="+00:00",
                sql_mode="STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION",
            )
        return connect(role)

    queued_id = str(uuid4())
    try:
        monkeypatch.setattr(db, "connect", connect_with_restricted_control)
        queued = db.enqueue_run(month, queued_id, source="hubnet")
        assert queued["status"] == "queued" and queued["running"] is True
        assert read.run_status(run_id=queued_id)["running"] is True
        with pytest.raises(db.WorkerBusy):
            db.enqueue_run(month, str(uuid4()), source="hubnet")
    finally:
        monkeypatch.setattr(db, "connect", connect)
        cleanup_conn = scratch_mysql.session()
        try:
            db.execute(cleanup_conn, f"DROP USER IF EXISTS `{ctl_user}`@`%`")
            cleanup_conn.commit()
        finally:
            cleanup_conn.close()

    monkeypatch.setattr(ingest, "fetch_month", lambda m: flight_records)
    served = worker.run_queued_once(connect=connect)
    assert served is not None and served["run_id"] == queued_id and served["status"] == "published"
    assert worker.run_queued_once(connect=connect) is None
    assert read.overview("2026-08")["meta"]["run_id"] == queued_id


def test_read_pool_reuses_connection_and_preserves_utc(monkeypatch, scratch_mysql):
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "store" / "sql" / "split"
    result_db = scratch_mysql.create("pool", [schema_dir / "db2_dashboard.sql"])
    monkeypatch.setenv("DASHBOARD_DB_HOST", scratch_mysql.host)
    monkeypatch.setenv("DASHBOARD_DB_PORT", str(scratch_mysql.port))
    monkeypatch.setenv("DASHBOARD_DB_USER", scratch_mysql.user)
    monkeypatch.setenv("DASHBOARD_DB_PASSWORD", scratch_mysql.password)
    monkeypatch.setenv("DASHBOARD_DB_DATABASE", result_db)
    monkeypatch.setenv("DASHBOARD_DB_POOL_SIZE", "2")
    db.reset_read_pools()

    seen_ids = []
    try:
        for _ in range(3):
            conn = read._connect()
            try:
                conn_id, tz = db.execute(conn, "SELECT CONNECTION_ID(), @@session.time_zone")[0]
                seen_ids.append(conn_id)
                assert tz == "+00:00"
            finally:
                read._close(conn)
        assert len(set(seen_ids)) < len(seen_ids)
    finally:
        db.reset_read_pools()


def test_real_dual_db_disaster_recovery_rebuild(monkeypatch, flight_records, make_frame, scratch_mysql):
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "store" / "sql" / "split"
    source_db = scratch_mysql.create("source_dr", [schema_dir / "db1_source.sql"])
    result_db = scratch_mysql.create("result_dr", [schema_dir / "db2_dashboard.sql"])

    def connect(role):
        return scratch_mysql.session(source_db if role == "source" else result_db)

    month = date(2026, 8, 1)
    original_id = str(uuid4())
    out = worker.run(month, lambda: flight_records, source="hubnet", connect=connect, run_id=original_id)
    assert out["status"] == "published"

    expected = reports.build(rules.build(make_frame(flight_records)))
    monkeypatch.setattr(db, "connect", connect)

    # Simulate total DB2 data loss while DB1 archive remains intact.
    db2_wipe = connect("dashboard_writer")
    try:
        for stmt in (
            "SET FOREIGN_KEY_CHECKS=0",
            "TRUNCATE TABLE flights",
            "TRUNCATE TABLE summaries",
            "TRUNCATE TABLE runs",
            "SET FOREIGN_KEY_CHECKS=1",
        ):
            db.execute(db2_wipe, stmt)
        db2_wipe.commit()
    finally:
        db2_wipe.close()

    assert read.months()["months"] == []

    # 1. Disaster-recovery rebuild restores DB2 using DB1's original run_id.
    restored = worker.rebuild(all_months=True, connect=connect)
    assert len(restored) == 1
    assert restored[0]["run_id"] == original_id and restored[0]["status"] == "published"
    assert read.overview("2026-08", original_id)["kpis"] == expected["kpis"]
    assert read.overview("2026-08", original_id)["metrics"] == expected["metrics"]

    # 2. Re-running rebuild without --force skips the already-published DB1 run.
    skipped = worker.rebuild(all_months=True, connect=connect)
    assert skipped[0]["run_id"] == original_id and skipped[0]["status"] == "published"

    # 3. Forcing rebuild mints a new UUID, supersedes old DB2 run, and keeps DB1 untouched.
    forced = worker.rebuild(month=month, force=True, connect=connect)
    forced_id = forced[0]["run_id"]
    assert forced_id != original_id and forced[0]["status"] == "published"
    assert read.run_status(run_id=original_id)["status"] == "superseded"
    assert read.overview("2026-08", forced_id)["kpis"] == expected["kpis"]

    db1_check = connect("source")
    try:
        rows = db.execute(db1_check, "SELECT COUNT(*) FROM source_records WHERE run_id=%s", (original_id,))
        assert rows[0][0] == len(flight_records)
        runs = db.execute(db1_check, "SELECT run_id FROM source_runs WHERE period_month=%s", (month,))
        assert [row[0] for row in runs] == [original_id]
    finally:
        db1_check.close()

    # 4. DB2 outage during worker.run still preserves the new raw archive in DB1 for rebuild recovery.
    outage_id = str(uuid4())

    def db2_down_connect(role):
        if role == "source":
            return scratch_mysql.session(source_db)
        raise mysql.connector.InterfaceError("DB2 unavailable during publish")

    with pytest.raises(mysql.connector.InterfaceError, match="DB2 unavailable"):
        worker.run(month, lambda: flight_records, source="hubnet", connect=db2_down_connect, run_id=outage_id)

    db1_saved = connect("source")
    try:
        saved_row = db.execute(db1_saved, "SELECT status, record_count FROM source_runs WHERE run_id=%s", (outage_id,))
        assert saved_row == [("completed", len(flight_records))]
    finally:
        db1_saved.close()

    recovered_outage = worker.rebuild(all_months=True, connect=connect)
    assert recovered_outage[0]["run_id"] == outage_id and recovered_outage[0]["status"] == "published"
    assert read.overview("2026-08", outage_id)["kpis"] == expected["kpis"]
