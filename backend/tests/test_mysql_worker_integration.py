"""Opt-in correctness test on a disposable MySQL 8.4 process."""

from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys

import mysql.connector
import pytest

from store import connection, read, write
from store.errors import RunOutcome, RunStatus
from checker import reports, rows
import worker


def test_mysql_publication_rollback_lock_and_recovery(monkeypatch, flight_records, make_frame, scratch_mysql):
    name = scratch_mysql.create("worker", [Path(__file__).parents[1] / "src" / "store" / "sql" / "legacy" / "single_db.sql"])
    monkeypatch.setenv("MYSQL_HOST", scratch_mysql.host)
    monkeypatch.setenv("MYSQL_PORT", str(scratch_mysql.port))
    monkeypatch.setenv("MYSQL_USER", scratch_mysql.user)
    monkeypatch.setenv("MYSQL_PASSWORD", scratch_mysql.password)
    monkeypatch.setenv("MYSQL_DATABASE", name)
    monkeypatch.setenv("SOURCE_DB_DATABASE", "")
    monkeypatch.setenv("DASHBOARD_DB_DATABASE", "")
    month = date(2026, 8, 1)
    def load():
        frame = make_frame(flight_records)
        frame.index = [11, 24, 38, 52, 76, 99]
        return frame
    expected_checked = rows.build(load())
    expected = reports.build(expected_checked)
    first_outcome = worker.run(month, load)
    assert first_outcome == RunOutcome(first_outcome.run_id, RunStatus.PUBLISHED, month="2026-08", source="file")
    first = first_outcome.run_id
    actual = read.summary_report(("global", "day", "airline", "day_airline"))
    for key in ("kpis", "metrics", "daily", "daily_by_airline", "scorecard"):
        assert actual[key] == expected[key]
    for mark, count in ((None, 5), ("lengkap", 4), ("tidak-lengkap", 1),
                        ("valid", 1), ("tidak-sesuai", 1), ("warning", 1)):
        page = read.findings(mark=mark, limit=1)
        assert page["total"] == count and len(page["rows"]) == 1
    matches = read.findings(airline="ZX", q="zx300", from_date="2026-08-02", to_date="2026-08-02")
    assert matches["total"] == 2
    assert all(row["airline"] == "ZX" and "ZX300" in row["title"] for row in matches["rows"])
    assert read.findings(q="cGk-SiN")["total"] >= 1
    assert read.findings(q="%")["total"] == 0
    paged = [row for offset in (0, 2, 4) for row in read.findings(offset=offset, limit=2, view="technical")["rows"]]
    expected_findings = sorted(
        (row for row, flagged in zip(expected["display_rows"], expected_checked.flags["IS_FINDING"]) if flagged),
        key=lambda row: (row["flt_date"], row["teknis"]["id"]),
    )
    assert [{k: v for k, v in row.items() if k != "row_no"} for row in paged] == expected_findings
    overview = read.overview("2026-08")
    assert overview["meta"]["run_id"] == first
    assert overview["daily"] == expected["daily"]
    brief = read.findings(month="2026-08", run_id=first)["rows"][0]
    assert "teknis" not in brief and "anggota" not in brief.get("dup", {})
    assert read.flight(brief["row_no"], "2026-08", first)["teknis"]
    assert read.summary_report(("day_airline",), "2026-08", first, "ZY")["daily_by_airline"] == [r for r in expected["daily_by_airline"] if r["airline"] == "ZY"]
    conn = connection.connect()
    try:
        def public():
            # Fresh read snapshot, as independent dashboard requests would use.
            conn.rollback()
            return write.execute(conn, "SELECT run_id FROM runs WHERE status='published'")[0][0]
        assert public() == first
        payload = write.execute(conn, "SELECT payload FROM summaries WHERE run_id=%s AND summary_key='global'", (first,))[0][0]
        assert json.loads(payload)["metrics"] == expected["metrics"]
        assert json.loads(payload)["kpis"] == expected["kpis"]
        assert write.execute(conn, "SELECT COUNT(*) FROM flights WHERE run_id=%s", (first,))[0][0] == 6
        conn.rollback()
        second_outcome = worker.run(month, load)
        assert second_outcome == RunOutcome(second_outcome.run_id, RunStatus.PUBLISHED, month="2026-08", source="file")
        second = second_outcome.run_id
        assert public() == second
        assert read.summary_report()["run_id"] == second
        assert write.execute(conn, "SELECT status FROM runs WHERE run_id=%s", (first,))[0][0] == "superseded"
        assert write.execute(conn, "SELECT COUNT(*) FROM flights")[0][0] == 6
        # Retrying a completed run cannot duplicate children or replace its status.
        with write.worker_lock(conn):
            with pytest.raises(ValueError, match="sudah selesai"):
                checked = rows.build(load())
                write.publish(conn, second, checked, reports.build(checked))
        assert public() == second
        original_execute = write.execute
        for failure_point in ("INSERT INTO flags", "SET status='published'"):
            def broken(c, sql, params=(), many=False):
                if failure_point in sql:
                    raise RuntimeError("Injected publication failure")
                return original_execute(c, sql, params, many=many)
            with monkeypatch.context() as patch:
                patch.setattr(write, "execute", broken)
                with pytest.raises(RuntimeError, match="Injected"):
                    worker.run(month, load)
            assert public() == second
            assert read.summary_report()["run_id"] == second
            assert write.execute(conn, "SELECT COUNT(*) FROM flights")[0][0] == 6
            assert write.execute(conn, "SELECT COUNT(*) FROM runs WHERE status='failed'")[0][0] >= 1
        # Invalid source months and empty sources cannot replace public results.
        for invalid_loader in (lambda: load().iloc[:0],):
            with pytest.raises(ValueError):
                worker.run(month, invalid_loader)
            assert public() == second
        with pytest.raises(ValueError):
            worker.run(date(2026, 9, 1), load)
        assert public() == second
        def oversized_source():
            frame = load()
            frame.loc[11, "airlines_id"] = "X" * 300
            return frame
        with pytest.raises(mysql.connector.Error):
            worker.run(month, oversized_source)
        assert public() == second
        assert write.execute(conn, "SELECT COUNT(*) FROM flights")[0][0] == 6

        env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
        conn.rollback()
        with write.worker_lock(conn):
            # This is a separate OS process using a separate MySQL connection.
            busy = subprocess.run([sys.executable, "-B", "-m", "worker", "--month", "2026-08",
                "--file", "must-not-be-loaded.json"], env=env, capture_output=True, text=True, timeout=20)
            assert busy.returncode == 2, busy.stderr
        child_code = """
from datetime import date
from store import connection, write
c = connection.connect()
with write.worker_lock(c):
    write.recover_interrupted(c)
    r = write.start_run(c, date(2026, 8, 1), 'synthetic-crash')
    print(r, flush=True)
    input()
"""
        child = subprocess.Popen([sys.executable, "-B", "-c", child_code], env=env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            # communicate(timeout) bounds startup; the child blocks on stdin until killed.
            import time
            deadline = time.monotonic() + 15
            interrupted = None
            while time.monotonic() < deadline:
                conn.rollback()
                pending = write.execute(conn, "SELECT run_id FROM runs WHERE source='synthetic-crash' AND status='running'")
                if pending:
                    interrupted = pending[0][0]
                    break
                if child.poll() is not None:
                    break
                time.sleep(0.1)
            assert interrupted is not None, "Child failed to reach persisted running state."
            child.kill()
            child.communicate(timeout=10)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=10)
        assert public() == second
        third_outcome = worker.run(month, load)
        assert third_outcome == RunOutcome(third_outcome.run_id, RunStatus.PUBLISHED, month="2026-08", source="file")
        third = third_outcome.run_id
        assert public() == third
        assert write.execute(conn, "SELECT status FROM runs WHERE run_id=%s", (interrupted,))[0][0] == "failed"
        assert write.execute(conn, "SELECT COUNT(*) FROM flights WHERE run_id=%s", (third,))[0][0] == 6
        def september():
            frame = load()
            frame["FLT_DATE"] += __import__("pandas").DateOffset(months=1)
            return frame
        september_outcome = worker.run(date(2026, 9, 1), september)
        assert september_outcome == RunOutcome(september_outcome.run_id, RunStatus.PUBLISHED, month="2026-09", source="file")
        september_id = september_outcome.run_id
        fourth_outcome = worker.run(month, load)  # Recheck older month after September.
        assert fourth_outcome == RunOutcome(fourth_outcome.run_id, RunStatus.PUBLISHED, month="2026-08", source="file")
        fourth = fourth_outcome.run_id
        assert read.months()["default_month"] == "2026-09"
        assert read.months()["months"][0]["run_id"] == september_id
        assert read.overview("2026-08")["meta"]["run_id"] == fourth
        with pytest.raises(read.ReplacedReport):
            read.overview("2026-08", first)
        with pytest.raises(read.ReplacedReport):
            read.findings(month="2026-08", run_id=first)
        assert read.run_status(run_id=first)["result_available"] is False
        with pytest.raises(LookupError):
            read.overview("2026-09", first)
        with pytest.raises(LookupError):
            read.overview("2026-10")
        with pytest.raises(ValueError):
            read.overview("2026-8")
        # Legacy owner+alias remain metadata, but both become unavailable.
        conn.rollback()
        with write.worker_lock(conn):
            alias = write.start_run(conn, month, 'legacy-alias')
            record_count, source_stamp = write.execute(conn, "SELECT record_count,source_stamp FROM runs WHERE run_id=%s", (fourth,))[0]
            write.execute(conn, "UPDATE runs SET status='superseded' WHERE period_month=%s AND status='published'", (month,))
            write.execute(
                conn,
                "UPDATE runs SET status='published',phase='Selesai',progress_pct=100,"
                "finished_at=UTC_TIMESTAMP(6),published_at=UTC_TIMESTAMP(6),"
                "record_count=%s,source_stamp=%s,result_run_id=%s WHERE run_id=%s",
                (record_count, source_stamp, fourth, alias),
            )
            conn.commit()
        assert read.overview('2026-08', alias)['meta']['run_id'] == alias
        # A reader holding a snapshot can finish its old response after deletion.
        reader = read._connect()
        assert read._select_run(reader, '2026-08', alias)['_data_run_id'] == fourth
        fifth_outcome = worker.run(month, load)
        assert fifth_outcome == RunOutcome(fifth_outcome.run_id, RunStatus.PUBLISHED, month="2026-08", source="file")
        fifth = fifth_outcome.run_id
        with reader.cursor() as q:
            q.execute('SELECT COUNT(*) FROM flights WHERE run_id=%s', (fourth,))
            assert q.fetchone()[0] == 6
        reader.close()
        for retired in (fourth, alias):
            with pytest.raises(read.ReplacedReport):
                read.overview('2026-08', retired)
            assert read.run_status(run_id=retired)['result_available'] is False
        assert read.overview('2026-09')['meta']['run_id'] == september_id
        assert read.overview('2026-08')['meta']['run_id'] == fifth
        # Corrupt cross-month ownership must block publication before deletion.
        conn.rollback()
        write.execute(conn, 'UPDATE runs SET result_run_id=%s WHERE run_id=%s', (september_id, alias))
        conn.commit()
        with pytest.raises(ValueError, match='lintas bulan'):
            worker.run(month, load)
        assert read.overview('2026-08')['meta']['run_id'] == fifth
        write.execute(conn, 'UPDATE runs SET result_run_id=%s WHERE run_id=%s', (fourth, alias))
        conn.commit()

    finally:
        conn.close()


def test_open_run_session_holds_mysql_lock_mid_run_and_releases_on_exit(
    scratch_mysql, make_frame,
):
    schema = Path(__file__).resolve().parents[1] / "src" / "store" / "sql" / "legacy" / "single_db.sql"
    db = scratch_mysql.create("lock_hold", [schema])
    month = date(2026, 8, 1)

    def connect():
        return scratch_mysql.session(db)

    second_attempted = False

    def load_while_holding_lock():
        nonlocal second_attempted
        second_attempted = True
        # Worker 1 is now inside open_run_session() after begin_run() committed status='running'.
        with pytest.raises(write.WorkerBusy):
            worker.run(month, load_frame=make_frame, connect=connect)
        return make_frame()

    first_outcome = worker.run(month, load_frame=load_while_holding_lock, connect=connect)
    assert first_outcome == RunOutcome(first_outcome.run_id, RunStatus.PUBLISHED, month="2026-08", source="file")
    first_id = first_outcome.run_id
    assert second_attempted is True
    assert first_id

    # Once open_run_session() exits, the MySQL session lock is released and a new run succeeds.
    next_outcome = worker.run(month, load_frame=make_frame, connect=connect)
    assert next_outcome == RunOutcome(next_outcome.run_id, RunStatus.PUBLISHED, month="2026-08", source="file")
    next_id = next_outcome.run_id
    assert next_id and next_id != first_id
