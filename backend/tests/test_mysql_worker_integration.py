"""Opt-in real MySQL 8.4 test. Creates and retains one isolated synthetic DB."""

from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import mysql.connector
import pytest

from db import connection, read, write
from pipeline import reports, rows
import worker


def test_mysql_publication_rollback_lock_and_recovery(monkeypatch, flight_records, make_frame, tmp_path):
    if os.environ.get("MYSQL_INTEGRATION") != "1":
        pytest.skip("Opt-in: MYSQL_INTEGRATION=1; requires local dev credentials and CREATE DATABASE.")
    name = "airline_checker_worker_test_" + uuid4().hex[:12]
    admin = connection.connect()
    try:
        write.execute(admin, f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
    finally:
        admin.close()
    monkeypatch.setenv("MYSQL_DATABASE", name)
    conn = connection.connect()
    try:
        schema = (Path(__file__).parents[1] / "src" / "db" / "schema.sql").read_text(encoding="utf-8")
        schema = "\n".join(line for line in schema.splitlines() if not line.lstrip().startswith("--"))
        for statement in schema.split(";"):
            if statement.strip():
                write.execute(conn, statement)
        conn.commit()
    finally:
        conn.close()
    print(f"Retained synthetic MySQL test database: {name}")
    month = date(2026, 8, 1)
    def load():
        frame = make_frame(flight_records)
        frame.index = [11, 24, 38, 52, 76, 99]
        return frame
    expected = reports.build(rows.build(load()))
    first = worker.run(month, load)
    actual = read.latest_report()
    for key in ("kpis", "metrics", "daily", "daily_by_airline", "scorecard", "insights"):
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
    assert [{k: v for k, v in row.items() if k != "row_no"} for row in paged] == expected["findings"]
    from etl_trace import Trace
    with Trace(tmp_path / "read-trace", "2026-08") as trace:
        overview = read.overview("2026-08")
    events = [json.loads(line) for line in trace.path.read_text().splitlines()]
    assert sum(e["operation"] == "read.mysql.connect" for e in events) == 1
    assert [e["count"] for e in events if e["operation"] == "sql.fetchall"] == [
        1 + len(expected["daily"]) + len(expected["scorecard"])]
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
        second = worker.run(month, load)
        assert public() == second
        assert read.latest_report()["run_id"] == second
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
            assert read.latest_report()["run_id"] == second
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
from db import connection, write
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
        third = worker.run(month, load)
        assert public() == third
        assert write.execute(conn, "SELECT status FROM runs WHERE run_id=%s", (interrupted,))[0][0] == "failed"
        assert write.execute(conn, "SELECT COUNT(*) FROM flights WHERE run_id=%s", (third,))[0][0] == 6
        def september():
            frame = load()
            frame["FLT_DATE"] += __import__("pandas").DateOffset(months=1)
            return frame
        september_id = worker.run(date(2026, 9, 1), september)
        fourth = worker.run(month, load)  # Recheck older month after September.
        assert read.months()["default_month"] == "2026-09"
        assert read.public_run_id() == september_id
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
            write.execute(conn, "UPDATE runs SET input_digest=%s,processing_digest=%s WHERE run_id=%s", (b'i'*32,b'p'*32,fourth))
            alias = write.start_run(conn, month, 'legacy-alias')
            write.set_run_digests(conn, alias, input_digest=b'i'*32, processing_digest=b'p'*32)
            write.publish_reference(conn, alias, fourth)
        assert read.overview('2026-08', alias)['meta']['run_id'] == alias
        # A reader holding a snapshot can finish its old response after deletion.
        reader = read._connect()
        assert read._select_run(reader, '2026-08', alias)['_data_run_id'] == fourth
        fifth = worker.run(month, load)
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
