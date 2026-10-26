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

from db import connection, write
from pipeline import reports, rows
import worker


def test_mysql_publication_rollback_lock_and_recovery(monkeypatch, flight_records, make_frame):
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
        assert write.execute(conn, "SELECT status FROM runs WHERE run_id=%s", (first,))[0][0] == "superseded"
        assert write.execute(conn, "SELECT COUNT(*) FROM flights")[0][0] == 12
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
            assert write.execute(conn, "SELECT COUNT(*) FROM flights")[0][0] == 12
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
        assert write.execute(conn, "SELECT COUNT(*) FROM flights")[0][0] == 12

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
    finally:
        conn.close()
