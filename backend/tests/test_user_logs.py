"""Unit and opt-in MySQL integration tests for append-only user activity logging."""

import importlib
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import mysql.connector
import pytest

from store import db, read

CONNECT = db.connect
LOG_USER = db.log_user


def _mock_conn():
    cur = MagicMock()
    cur.with_rows = False
    conn = MagicMock()
    conn.in_transaction = False
    conn.cursor.return_value.__enter__.return_value = cur
    return conn, cur


def test_log_user_truncates_columns_and_clamps_negative_ms(monkeypatch):
    conn, cur = _mock_conn()
    monkeypatch.setattr(db, "connect", lambda role: conn)

    LOG_USER("192.168.1.10", "0123456789abcdef", "GET", "/api/" + "x" * 80, 200, -5, "q=" + "a" * 300)

    sql, params = cur.execute.call_args.args
    assert "INSERT INTO user_logs" in sql
    ip_val, visitor_val, method, route, status, ms, query = params
    assert ip_val == "192.168.1.10"
    assert visitor_val == "0123456789abcdef"
    assert method == "GET"
    assert len(route) == 64
    assert status == 200
    assert ms == 0
    assert len(query) == 255
    conn.commit.assert_called_once()
    conn.close.assert_called_once()


def test_log_user_handles_ipv6_missing_fields_and_empty_route(monkeypatch):
    conn, cur = _mock_conn()
    monkeypatch.setattr(db, "connect", lambda role: conn)

    LOG_USER("2001:db8::1", None, "GET", "", 404, 12, "")
    ip_val, visitor_val, _, route, _, ms, query = cur.execute.call_args.args[1]
    assert ip_val == "2001:db8::1"
    assert visitor_val is None
    assert route == "/"
    assert ms == 12
    assert query is None


def test_log_user_swallows_db_error_and_rolls_back_dirty_pooled_connection(monkeypatch):
    conn, cur = _mock_conn()
    conn.in_transaction = True
    cur.execute.side_effect = mysql.connector.Error("db down")
    monkeypatch.setattr(db, "connect", lambda role: conn)

    LOG_USER("127.0.0.1", None, "GET", "/api/months", 200, 5, None)

    conn.rollback.assert_called_once()
    conn.close.assert_called_once()


def test_middleware_sets_session_cookie_normalizes_route_skips_polling_and_replaces_bad_cookie(monkeypatch):
    api_module = importlib.import_module("api.app")
    recorded = []
    monkeypatch.setattr(db, "log_user", lambda *args: recorded.append(args))
    monkeypatch.setattr(read, "months", lambda: {"months": [], "default_month": None})
    monkeypatch.setattr(read, "flight", lambda *args, **kwargs: {"row_no": 42})
    monkeypatch.setattr(read, "run_status", lambda *args, **kwargs: {"running": False})

    with TestClient(api_module.app) as client:
        r1 = client.get("/api/months", headers={"X-User": "forged-admin"})
        assert r1.status_code == 200
        vid_hex = r1.cookies.get("dca_vid")
        assert vid_hex and len(vid_hex) == 16
        assert "set-cookie" in r1.headers
        assert "max-age" not in r1.headers["set-cookie"].lower()

        r2 = client.get("/api/flights/42?month=2026-08&run_id=00000000-0000-4000-8000-000000000001")
        assert r2.status_code == 200
        assert "set-cookie" not in r2.headers

        r3 = client.get("/api/runs/status")
        assert r3.status_code == 200

        client.cookies.set("dca_vid", "not-valid-hex!!")
        r4 = client.get("/api/months")
        assert r4.status_code == 200
        assert len(r4.cookies.get("dca_vid", "")) == 16
        assert r4.cookies.get("dca_vid") != "not-valid-hex!!"

    assert len(recorded) == 3
    assert recorded[0][1] == vid_hex
    assert recorded[0][2:5] == ("GET", "/api/months", 200)
    assert recorded[1][1] == vid_hex
    assert recorded[1][2:5] == ("GET", "/api/flights/{row_no}", 200)
    assert recorded[1][6] == "month=2026-08&run_id=00000000-0000-4000-8000-000000000001"


def test_export_beacons_log_through_single_middleware_path(monkeypatch):
    api_module = importlib.import_module("api.app")
    recorded = []
    monkeypatch.setattr(db, "log_user", lambda *args: recorded.append(args))

    with TestClient(api_module.app) as client:
        r_csv = client.post("/api/export/csv?month=2026-08&rows=5")
        assert r_csv.status_code == 204
        vid_hex = r_csv.cookies.get("dca_vid")
        assert vid_hex and len(vid_hex) == 16

        r_xlsx = client.post("/api/export/xlsx?month=2026-08&rows=5")
        assert r_xlsx.status_code == 204

        assert client.post("/api/export/unknown").status_code == 404

    assert len(recorded) == 3
    assert recorded[0][1] == vid_hex
    assert recorded[0][2:5] == ("POST", "/api/export/csv", 204)
    assert recorded[0][6] == "month=2026-08&rows=5"
    assert recorded[1][1] == vid_hex
    assert recorded[1][2:5] == ("POST", "/api/export/xlsx", 204)
    assert recorded[2][2:5] == ("POST", "/api/export/unknown", 404)


def test_user_logs_mysql_append_only_grant_and_pool_reuse(scratch_mysql, monkeypatch):
    schema_dir = Path(__file__).resolve().parents[1] / "src" / "store" / "sql" / "split"
    dashboard_db = scratch_mysql.create("logs", [schema_dir / "db2_dashboard.sql"])
    reader_user = f"r_{scratch_mysql._run}"
    reader_pass = "reader-test-pass"

    admin = scratch_mysql.session()
    try:
        with admin.cursor() as cur:
            cur.execute("CREATE USER %s@'%%' IDENTIFIED BY %s", (reader_user, reader_pass))
            cur.execute(f"GRANT SELECT ON `{dashboard_db}`.* TO %s@'%%'", (reader_user,))
            cur.execute(f"GRANT INSERT ON `{dashboard_db}`.user_logs TO %s@'%%'", (reader_user,))
            cur.execute("FLUSH PRIVILEGES")
        admin.commit()
    finally:
        admin.close()

    monkeypatch.setattr(db, "connect", CONNECT)
    monkeypatch.setenv("DASHBOARD_DB_HOST", scratch_mysql.host)
    monkeypatch.setenv("DASHBOARD_DB_PORT", str(scratch_mysql.port))
    monkeypatch.setenv("DASHBOARD_DB_DATABASE", dashboard_db)
    monkeypatch.setenv("DB_READER_USER", reader_user)
    monkeypatch.setenv("DB_READER_PASSWORD", reader_pass)
    monkeypatch.setenv("DASHBOARD_DB_POOL_SIZE", "1")
    db.reset_read_pools()

    try:
        assert read.months() == {"months": [], "default_month": None}
        LOG_USER("10.20.30.40", "a1b2c3d4e5f60708", "GET", "/api/overview", 200, 17, "month=2026-08")
        assert read.months() == {"months": [], "default_month": None}

        conn = db.connect("read")
        try:
            rows = db.execute(conn, "SELECT ip, visitor, method, route, status, ms, params FROM user_logs")
            assert rows == [("10.20.30.40", "a1b2c3d4e5f60708", "GET", "/api/overview", 200, 17, "month=2026-08")]
            with pytest.raises(mysql.connector.Error):
                db.execute(conn, "UPDATE user_logs SET status = 500")
            with pytest.raises(mysql.connector.Error):
                db.execute(conn, "DELETE FROM user_logs")
            with pytest.raises(mysql.connector.Error):
                db.execute(conn, "INSERT INTO runs (run_id,period_month,source,status,started_at,schema_version) VALUES ('x','2026-08-01','hubnet','queued',UTC_TIMESTAMP(6),5)")
        finally:
            conn.rollback()
            conn.close()
    finally:
        db.reset_read_pools()
        cleanup = scratch_mysql.session()
        try:
            with cleanup.cursor() as cur:
                cur.execute("DROP USER IF EXISTS %s@'%%'", (reader_user,))
                cur.execute("FLUSH PRIVILEGES")
            cleanup.commit()
        finally:
            cleanup.close()
