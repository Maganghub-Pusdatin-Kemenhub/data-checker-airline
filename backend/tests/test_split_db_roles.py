"""The API and builder must not fall back to credentials for another role."""

import pytest
from store import connection, errors, read

CONNECT = connection.connect


@pytest.fixture(autouse=True)
def restore_routing_function(monkeypatch):
    # All driver calls below are mocked; exercise the real routing function.
    monkeypatch.setattr(connection, "connect", CONNECT)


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
    monkeypatch.setattr(connection.mysql.connector, "connect", fake_connect)
    read._connect()
    assert captured["host"] == "dashboard-host"
    assert captured["user"] == "reader"
    assert captured["database"] == "dashboard"
    assert captured["transaction"]["readonly"] is True


def test_missing_builder_reader_account_never_uses_ingest_writer(monkeypatch):
    monkeypatch.setenv("SOURCE_DB_DATABASE", "source")
    monkeypatch.setenv("SOURCE_DB_USER", "ingest-writer")
    monkeypatch.delenv("SOURCE_DB_READER_USER", raising=False)
    with pytest.raises(errors.DatabaseConfigurationError, match="SOURCE_DB_READER_USER"):
        connection.connect("source_read")


def test_source_writer_needs_no_dashboard_configuration(monkeypatch):
    monkeypatch.setenv("SOURCE_DB_DATABASE", "source")
    monkeypatch.setenv("SOURCE_DB_USER", "ingest")
    monkeypatch.setenv("SOURCE_DB_HOST", "source-host")
    monkeypatch.setenv("SOURCE_DB_PORT", "14321")
    monkeypatch.delenv("DASHBOARD_DB_DATABASE", raising=False)
    monkeypatch.delenv("DASHBOARD_DB_USER", raising=False)
    monkeypatch.setattr(connection.mysql.connector, "connect", lambda **kw: kw)
    result = connection.connect("source")
    assert result["host"] == "source-host"
    assert result["user"] == "ingest"


def test_split_role_cannot_silently_fall_back_to_localhost(monkeypatch):
    monkeypatch.setenv("SOURCE_DB_DATABASE", "source")
    monkeypatch.setenv("SOURCE_DB_USER", "ingest")
    monkeypatch.delenv("SOURCE_DB_HOST", raising=False)
    with pytest.raises(errors.DatabaseConfigurationError, match="SOURCE_DB_HOST"):
        connection.connect("source")


@pytest.mark.parametrize("bad_size", ["0", "33", "abc"])
def test_invalid_dashboard_pool_size_raises_configuration_error(monkeypatch, bad_size):
    monkeypatch.setenv("DASHBOARD_DB_DATABASE", "dashboard")
    monkeypatch.setenv("DASHBOARD_DB_USER", "reader")
    monkeypatch.setenv("DASHBOARD_DB_HOST", "dashboard-host")
    monkeypatch.setenv("DASHBOARD_DB_PORT", "14322")
    monkeypatch.setenv("DASHBOARD_DB_POOL_SIZE", bad_size)
    with pytest.raises(errors.DatabaseConfigurationError, match="DASHBOARD_DB_POOL_SIZE"):
        connection.connect("read")
