"""Reject measuring a MySQL launcher or an unrelated listener as the server."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("psutil", reason="Optional Windows benchmark instrumentation")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dev"))
import stage1_experiment as experiment


@pytest.fixture
def instance(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    pid_file = data / "instance.pid"
    pid_file.write_text("300")
    server = object.__new__(experiment.Server)
    server.data = data
    server.port = 14320
    server.bin = tmp_path / "bin"
    server.process = SimpleNamespace(pid=100)
    monkeypatch.setattr(experiment, "sql", lambda *args: [(str(data), str(pid_file), 14320, "server-uuid")])
    mysqld_name = "mysqld.exe" if os.name == "nt" else "mysqld"
    child = SimpleNamespace(pid=300, exe=lambda: str(server.bin / mysqld_name),
                            parents=lambda: [server.process], create_time=lambda: 1234.0)
    monkeypatch.setattr(experiment.psutil, "Process", lambda pid: child if pid == 300 else None)
    listener = SimpleNamespace(status=experiment.psutil.CONN_LISTEN,
                               laddr=SimpleNamespace(port=14320), pid=300)
    monkeypatch.setattr(experiment.psutil, "net_connections", lambda **kwargs: [listener])
    return server, child, listener, pid_file


def test_monitor_uses_mysql_pid_file_and_tcp_owner_instead_of_popen_pid(instance):
    server, _, _, _ = instance
    identity = server.verify_identity(object())
    assert identity["server_pid"] == 300
    assert identity["listener_pid"] == 300
    assert identity["launcher_pid"] == 100


def test_rejects_pid_file_listener_mismatch(instance):
    server, _, listener, _ = instance
    listener.pid = server.process.pid
    with pytest.raises(RuntimeError, match="PID-file/listener mismatch"):
        server.verify_identity(object())


def test_rejects_unrelated_mysql_process(instance):
    server, child, _, _ = instance
    child.parents = list
    with pytest.raises(RuntimeError, match="not owned"):
        server.verify_identity(object())


def test_rejects_unexpected_executable(instance):
    server, child, _, _ = instance
    child.exe = lambda: str(server.bin / "another.exe")
    with pytest.raises(RuntimeError, match="expected MySQL executable"):
        server.verify_identity(object())


@pytest.mark.parametrize("settings", [None, {}, {"buffer_pool_bytes": 1}])
def test_cannot_start_benchmark_with_fallback_or_incomplete_settings(tmp_path, settings):
    with pytest.raises(ValueError, match="Captured baseline MySQL settings are required"):
        experiment.Server("test", 14320, tmp_path / "should-not-exist", tmp_path, settings)
    assert not (tmp_path / "should-not-exist").exists()


def test_discard_data_works_without_windows_file_attribute_constant(tmp_path, monkeypatch):
    data = (tmp_path / "data").resolve()
    data.mkdir()
    (data / "ibdata1").write_text("x", encoding="utf-8")
    server = object.__new__(experiment.Server)
    server.role = "test"
    server.port = 14321
    server.data = data
    server.process = None
    orig_lstat = type(data).lstat
    monkeypatch.setattr(
        type(data),
        "lstat",
        lambda path: SimpleNamespace(st_mode=orig_lstat(path).st_mode) if path == data else orig_lstat(path),
    )
    monkeypatch.setattr(experiment.psutil, "net_connections", lambda **kwargs: [])

    server.discard_data()
    assert not data.exists()
