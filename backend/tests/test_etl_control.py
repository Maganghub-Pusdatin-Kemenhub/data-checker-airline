from contextlib import nullcontext
from unittest.mock import Mock
from uuid import UUID

import httpx
import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

import config
import trigger_etl
from api import etl_app

RUN_ID = "00000000-0000-4000-8000-000000000021"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "synthetic-control-token")
    monkeypatch.setattr(etl_app, "_recover_all_if_idle", lambda: None)
    with TestClient(etl_app.app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_etl_routes_require_the_shared_bearer_token(client, monkeypatch):
    start = client.post("/runs", params={"month": "2026-08", "run_id": RUN_ID})
    status = client.get(f"/runs/{RUN_ID}")
    assert start.status_code == status.status_code == 401
    assert start.headers["www-authenticate"] == "Bearer"

    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "")
    missing = client.get(f"/runs/{RUN_ID}", headers={"Authorization": "Bearer synthetic-control-token"})
    assert missing.status_code == 503


def test_new_run_returns_202_only_after_worker_start_receipt(client, monkeypatch):
    accepted = {"run_id": RUN_ID, "month": "2026-08", "status": "running",
                "running": True, "pct": 5, "fase": "Memuat sumber", "error": None}
    monkeypatch.setattr(etl_app, "_status", lambda run_id: None)
    monkeypatch.setattr(etl_app, "_spawn_worker", lambda month, run_id: JSONResponse(status_code=202, content=accepted))
    response = client.post("/runs", params={"month": "2026-08", "run_id": RUN_ID},
                           headers={"Authorization": "Bearer synthetic-control-token"})
    assert response.status_code == 202
    assert response.json() == accepted


def test_replaying_terminal_run_returns_existing_result_without_spawn(client, monkeypatch):
    existing = {"run_id": RUN_ID, "month": "2026-08", "status": "failed",
                "running": False, "pct": 5, "fase": "Gagal", "error": "ValueError"}
    spawn = Mock()
    monkeypatch.setattr(etl_app, "_status", lambda run_id: existing)
    monkeypatch.setattr(etl_app, "_spawn_worker", spawn)
    response = client.post("/runs", params={"month": "2026-08", "run_id": RUN_ID},
                           headers={"Authorization": "Bearer synthetic-control-token"})
    assert response.status_code == 200
    assert response.json() == existing
    spawn.assert_not_called()


def test_replaying_id_for_a_different_month_returns_conflict(client, monkeypatch):
    existing = {"run_id": RUN_ID, "month": "2026-08", "status": "failed",
                "running": False, "pct": 0, "fase": "Gagal", "error": None}
    monkeypatch.setattr(etl_app, "_status", lambda run_id: existing)
    response = client.post("/runs", params={"month": "2026-09", "run_id": RUN_ID},
                           headers={"Authorization": "Bearer synthetic-control-token"})
    assert response.status_code == 409


def test_status_route_returns_exact_run_state(client, monkeypatch):
    expected = {"run_id": RUN_ID, "month": "2026-08", "status": "superseded",
                "running": False, "pct": 100, "fase": "Selesai", "error": None}
    monkeypatch.setattr(etl_app, "_status", lambda run_id: expected)
    response = client.get(f"/runs/{RUN_ID}", headers={"Authorization": "Bearer synthetic-control-token"})
    assert response.status_code == 200
    assert response.json() == expected


def test_worker_busy_returns_conflict_when_no_requested_run_exists(monkeypatch):
    class BusyProcess:
        stdout = iter(["Worker lain masih berjalan.\n"])
        returncode = 2

        def wait(self):
            return self.returncode

    monkeypatch.setattr(etl_app.subprocess, "Popen", lambda *a, **k: BusyProcess())
    monkeypatch.setattr(etl_app, "_status", lambda run_id: None)
    monkeypatch.setattr(etl_app, "_recover_interrupted_if_idle", lambda run_id: None)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        etl_app._spawn_worker("2026-08", RUN_ID)
    assert exc.value.status_code == 409


def test_startup_receipt_is_post_commit_and_month_mismatch_is_conflict(monkeypatch):
    class StartedProcess:
        stdout = iter([f"Started run: {RUN_ID}\n"])
        returncode = 0

        def wait(self):
            return self.returncode

    commands = []
    monkeypatch.setattr(etl_app.subprocess, "Popen", lambda command, **kwargs: commands.append(command) or StartedProcess())
    monkeypatch.setattr(etl_app, "_recover_interrupted_if_idle", lambda run_id: None)
    monkeypatch.setattr(etl_app, "_status", lambda run_id: {
        "run_id": run_id, "month": "2026-08", "status": "running",
        "running": True, "pct": 5, "fase": "Memuat sumber", "error": None,
    })
    response = etl_app._spawn_worker("2026-08", RUN_ID)
    assert response.status_code == 202
    assert commands[0][-5:] == ["--month", "2026-08", "--hubnet", "--run-id", RUN_ID]

    monkeypatch.setattr(etl_app, "_status", lambda run_id: {
        "run_id": run_id, "month": "2026-08", "status": "running",
        "running": True, "pct": 5, "fase": "Memuat sumber", "error": None,
    })
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        etl_app._response_for_status(etl_app._status(RUN_ID), "2026-09")
    assert exc.value.status_code == 409


def test_startup_recovery_only_changes_rows_when_global_worker_lock_is_free(monkeypatch):
    conn = Mock()
    monkeypatch.setattr(etl_app.connection, "connect", lambda: conn)
    recover = Mock()
    monkeypatch.setattr(etl_app.write, "recover_interrupted", recover)
    monkeypatch.setattr(etl_app.write, "worker_lock", lambda c: nullcontext())
    etl_app._recover_all_if_idle()
    recover.assert_called_once_with(conn)
    conn.close.assert_called_once()

    conn.reset_mock()
    recover.reset_mock()
    monkeypatch.setattr(etl_app.write, "worker_lock", lambda c: (_ for _ in ()).throw(etl_app.write.WorkerBusy()))
    etl_app._recover_all_if_idle()
    recover.assert_not_called()
    conn.close.assert_called_once()


def test_status_poll_recovers_stale_running_row_through_etl_control(client, monkeypatch):
    running = {"run_id": RUN_ID, "month": "2026-08", "status": "running",
               "running": True, "pct": 50, "fase": "Menyusun temuan", "error": None}
    failed = {**running, "status": "failed", "running": False, "fase": "Terputus", "error": "Worker crash"}
    status = Mock(side_effect=[running, failed])
    recover = Mock()
    monkeypatch.setattr(etl_app, "_status", status)
    monkeypatch.setattr(etl_app, "_recover_interrupted_if_idle", recover)
    response = client.get(f"/runs/{RUN_ID}", headers={"Authorization": "Bearer synthetic-control-token"})
    assert response.status_code == 200
    assert response.json() == failed
    recover.assert_called_once_with(RUN_ID)


def test_trigger_cli_retries_lost_post_with_same_uuid_and_polls_exact_run(monkeypatch, capsys):
    fixed_id = UUID(RUN_ID)
    monkeypatch.setattr(trigger_etl, "uuid4", lambda: fixed_id)
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "synthetic-control-token")
    monkeypatch.setattr(config, "ETL_BASE_URL", "http://etl.test")
    monkeypatch.setattr(config, "ETL_POLL_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(trigger_etl.time, "sleep", lambda _: None)
    post_calls = []
    get_calls = []

    class Client:
        def __init__(self, *args, **kwargs):
            self.posts = 0
            self.gets = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, path, params, headers, **kwargs):
            post_calls.append((path, params.copy(), headers.copy()))
            self.posts += 1
            if self.posts == 1:
                raise httpx.ReadTimeout("reply lost")
            return httpx.Response(202, json={"run_id": RUN_ID, "month": "2026-08", "status": "running"})

        def get(self, path, headers, **kwargs):
            get_calls.append((path, headers.copy()))
            self.gets += 1
            if self.gets == 1:
                return httpx.Response(404, json={"detail": "not found yet"})
            state = "running" if self.gets == 2 else "published"
            return httpx.Response(200, json={
                "run_id": RUN_ID, "month": "2026-08", "status": state,
                "running": state == "running", "pct": 100 if state == "published" else 5,
                "fase": "Selesai" if state == "published" else "Memuat sumber", "error": None,
            })

    code = trigger_etl.execute("2026-08", timeout_seconds=5, client_factory=Client)
    assert code == 0
    assert len(post_calls) == 2
    assert post_calls[0][1] == post_calls[1][1] == {"month": "2026-08", "run_id": RUN_ID}
    assert all(path == f"/runs/{RUN_ID}" for path, _ in get_calls)
    assert "run_id=" + RUN_ID in capsys.readouterr().out


def test_trigger_cli_rejects_failed_run_and_reports_id(monkeypatch, capsys):
    monkeypatch.setattr(trigger_etl, "uuid4", lambda: UUID(RUN_ID))
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "synthetic-control-token")
    monkeypatch.setattr(config, "ETL_BASE_URL", "http://etl.test")
    monkeypatch.setattr(config, "ETL_POLL_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(trigger_etl.time, "sleep", lambda _: None)

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return httpx.Response(200, json={"run_id": RUN_ID, "month": "2026-08", "status": "failed"})

        def get(self, *args, **kwargs):
            return httpx.Response(200, json={
                "run_id": RUN_ID, "month": "2026-08", "status": "failed",
                "running": False, "pct": 5, "fase": "Gagal", "error": "ValueError",
            })

    assert trigger_etl.execute("2026-08", timeout_seconds=5, client_factory=Client) == 1
    output = capsys.readouterr().out
    assert f"run_id={RUN_ID}" in output
    assert "gagal: ValueError" in output


def test_trigger_cli_does_not_retry_busy_request_as_a_queue(monkeypatch, capsys):
    monkeypatch.setattr(trigger_etl, "uuid4", lambda: UUID(RUN_ID))
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "synthetic-control-token")
    monkeypatch.setattr(config, "ETL_BASE_URL", "http://etl.test")
    post_count = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            post_count.append(1)
            return httpx.Response(409, json={"detail": "Worker busy"})

        def get(self, *args, **kwargs):
            return httpx.Response(404, json={"detail": "Run tidak ditemukan"})

    assert trigger_etl.execute("2026-08", timeout_seconds=5, client_factory=Client) == 1
    assert len(post_count) == 1
    assert "tidak dimasukkan ke antrean" in capsys.readouterr().out


def test_trigger_cli_bounds_each_http_call_by_remaining_overall_timeout(monkeypatch, capsys):
    monkeypatch.setattr(trigger_etl, "uuid4", lambda: UUID(RUN_ID))
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "synthetic-control-token")
    monkeypatch.setattr(config, "ETL_BASE_URL", "http://etl.test")
    monkeypatch.setattr(config, "ETL_POLL_INTERVAL_SECONDS", 0.001)
    call_timeouts = []

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, timeout, **kwargs):
            call_timeouts.append(timeout)
            raise httpx.ReadTimeout("reply lost")

        def get(self, *args, timeout, **kwargs):
            call_timeouts.append(timeout)
            return httpx.Response(404, json={"detail": "not found"})

    assert trigger_etl.execute("2026-08", timeout_seconds=0.02, client_factory=Client) == 1
    assert call_timeouts
    assert all(0 < timeout <= 0.020001 for timeout in call_timeouts), call_timeouts
    assert "worker tidak dibatalkan" in capsys.readouterr().out


def test_trigger_cli_rejects_nonobject_acceptance_body(monkeypatch, capsys):
    monkeypatch.setattr(trigger_etl, "uuid4", lambda: UUID(RUN_ID))
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "synthetic-control-token")
    monkeypatch.setattr(config, "ETL_BASE_URL", "http://etl.test")

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return httpx.Response(202, json=None)

    assert trigger_etl.execute("2026-08", timeout_seconds=5, client_factory=Client) == 1
    assert "respons yang tidak sah" in capsys.readouterr().out


@pytest.mark.parametrize("bad", ["nan", "inf", "0", "-1"])
def test_trigger_timeout_argument_rejects_nonfinite_or_nonpositive_values(bad):
    from argparse import ArgumentTypeError

    with pytest.raises(ArgumentTypeError):
        trigger_etl._positive_seconds(bad)


@pytest.mark.parametrize("name,value,expected", [
    ("SIMULATION_MODE", "true", True), ("SIMULATION_MODE", "off", False),
])
def test_config_boolean_parser_handles_explicit_values(name, value, expected, monkeypatch):
    monkeypatch.setenv(name, value)
    assert config._env_bool(name, default=not expected) is expected


def test_config_boolean_parser_rejects_ambiguous_values(monkeypatch):
    monkeypatch.setenv("SIMULATION_MODE", "perhaps")
    with pytest.raises(ValueError, match="SIMULATION_MODE"):
        config._env_bool("SIMULATION_MODE")
