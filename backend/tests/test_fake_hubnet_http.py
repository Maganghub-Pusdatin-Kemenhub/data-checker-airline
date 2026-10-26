"""Real loopback HTTP checks for the simulator and the actual HUBNET client."""

import importlib.util
from pathlib import Path
import socket
import threading
import time

import httpx
import pytest
import uvicorn

import config
from ingest import hubnet_client

# Capture before isolated_runtime disables networking. Only this test server's
# loopback port is permitted by the fixture below; external HTTP stays blocked.
_real_handle_request = httpx.HTTPTransport.handle_request


@pytest.fixture
def simulator(monkeypatch):
    path = Path(__file__).parents[1] / "dev" / "fake_hubnet.py"
    spec = importlib.util.spec_from_file_location("synthetic_hubnet", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._state["scenario"] = "ok"
    monkeypatch.setenv("FAKE_HUBNET_USER", config.HUBNET_USER)
    monkeypatch.setenv("FAKE_HUBNET_PASS", config.HUBNET_PASS)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.listen(128)
    def local_only(transport, request):
        assert request.url.host == "127.0.0.1" and request.url.port == port
        return _real_handle_request(transport, request)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", local_only)
    monkeypatch.setattr(config, "HUBNET_BASE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(hubnet_client, "PAGE_SIZE", 3)
    server = uvicorn.Server(uvicorn.Config(module.app, log_level="error", lifespan="off", ws="none"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started:
            if time.monotonic() >= deadline or not thread.is_alive():
                pytest.fail("Loopback simulator did not start.")
            time.sleep(0.01)
        yield module
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
        assert not thread.is_alive(), "Loopback simulator did not stop."


def test_date_filter_and_pagination_use_actual_http(simulator):
    expected = [r for r in simulator.RECORDS if r["FLT_DATE"].startswith("2026-08-01")]
    actual = hubnet_client.fetch_pax("2026-08-01")
    assert len(expected) > hubnet_client.PAGE_SIZE
    assert actual == expected
    assert len({r["id"] for r in actual}) == len(expected)
    assert hubnet_client.fetch_pax("2026-09-01") == []
    other = hubnet_client.fetch_pax("2026-08-02")
    assert other and all(r["FLT_DATE"].startswith("2026-08-02") for r in other)
    assert {r["id"] for r in actual}.isdisjoint(r["id"] for r in other)


def test_invalid_date_is_rejected_over_http(simulator):
    for value in ("not-a-date", "2026-02-30", "2026-8-1"):
        with pytest.raises(httpx.HTTPStatusError) as caught:
            hubnet_client.fetch_pax(value)
        assert caught.value.response.status_code == 400


@pytest.mark.parametrize("scenario, error", [
    ("fail_page2", httpx.HTTPStatusError),
    ("no_pagination", hubnet_client.ResponsTidakLengkap),
    ("unauthorized", httpx.HTTPStatusError),
])
def test_simulator_failures_do_not_return_partial_success(simulator, scenario, error):
    simulator._state["scenario"] = scenario
    with pytest.raises(error):
        hubnet_client.fetch_pax("2026-08-01")
