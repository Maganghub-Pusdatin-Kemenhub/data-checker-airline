"""The API and worker must not fall back to credentials for another role."""

import pytest
from store import db, read

CONNECT = db.connect


@pytest.fixture(autouse=True)
def restore_routing_function(monkeypatch):
    monkeypatch.setattr(db, "connect", CONNECT)


def test_dashboard_reader_needs_no_source_credentials(monkeypatch):
    monkeypatch.setenv("DASHBOARD_DB_DATABASE", "dashboard")
    monkeypatch.setenv("DASHBOARD_DB_USER", "reader")
    monkeypatch.setenv("DASHBOARD_DB_HOST", "dashboard-host")
    monkeypatch.setenv("DASHBOARD_DB_PORT", "14322")
    monkeypatch.delenv("SOURCE_DB_USER", raising=False)
    captured = {}

    class Session:
        def start_transaction(self, **kwargs):
            captured["transaction"] = kwargs

    def fake_connect(**kwargs):
        captured.update(kwargs)
        return Session()

    monkeypatch.setattr(db.mysql.connector, "connect", fake_connect)
    read._connect()
    assert captured["host"] == "dashboard-host"
    assert captured["user"] == "reader"
    assert captured["database"] == "dashboard"
    assert captured["transaction"]["readonly"] is True


def test_source_writer_needs_no_dashboard_configuration(monkeypatch):
    monkeypatch.setenv("SOURCE_DB_DATABASE", "source")
    monkeypatch.setenv("SOURCE_DB_USER", "ingest")
    monkeypatch.setenv("SOURCE_DB_HOST", "source-host")
    monkeypatch.setenv("SOURCE_DB_PORT", "14321")
    monkeypatch.delenv("DASHBOARD_DB_DATABASE", raising=False)
    monkeypatch.delenv("DASHBOARD_DB_USER", raising=False)
    monkeypatch.setattr(db.mysql.connector, "connect", lambda **kw: kw)
    result = db.connect("source")
    assert result["host"] == "source-host"
    assert result["user"] == "ingest"


def test_split_role_cannot_silently_fall_back_to_localhost(monkeypatch):
    monkeypatch.setenv("SOURCE_DB_DATABASE", "source")
    monkeypatch.setenv("SOURCE_DB_USER", "ingest")
    monkeypatch.delenv("SOURCE_DB_HOST", raising=False)
    with pytest.raises(db.DatabaseConfigurationError, match="SOURCE_DB_HOST"):
        db.connect("source")


def test_etl_control_needs_no_source_or_writer_credentials(monkeypatch):
    monkeypatch.setenv("DASHBOARD_DB_DATABASE", "dashboard")
    monkeypatch.setenv("DASHBOARD_DB_CONTROL_USER", "airline_etl_control")
    monkeypatch.setenv("DASHBOARD_DB_HOST", "dashboard-host")
    monkeypatch.setenv("DASHBOARD_DB_PORT", "14322")
    monkeypatch.delenv("SOURCE_DB_HOST", raising=False)
    monkeypatch.delenv("SOURCE_DB_USER", raising=False)
    monkeypatch.delenv("DASHBOARD_DB_WRITER_USER", raising=False)
    monkeypatch.setattr(db.mysql.connector, "connect", lambda **kw: kw)
    result = db.connect("etl_control")
    assert result["host"] == "dashboard-host"
    assert result["user"] == "airline_etl_control"
    assert result["database"] == "dashboard"


@pytest.mark.parametrize("bad_size", ["0", "33", "abc"])
def test_invalid_dashboard_pool_size_raises_configuration_error(monkeypatch, bad_size):
    monkeypatch.setenv("DASHBOARD_DB_DATABASE", "dashboard")
    monkeypatch.setenv("DASHBOARD_DB_USER", "reader")
    monkeypatch.setenv("DASHBOARD_DB_HOST", "dashboard-host")
    monkeypatch.setenv("DASHBOARD_DB_PORT", "14322")
    monkeypatch.setenv("DASHBOARD_DB_POOL_SIZE", bad_size)
    with pytest.raises(db.DatabaseConfigurationError, match="DASHBOARD_DB_POOL_SIZE"):
        db.connect("read")
