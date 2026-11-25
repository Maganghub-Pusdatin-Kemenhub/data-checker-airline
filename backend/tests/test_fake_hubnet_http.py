"""Real loopback HTTP checks for the simulator and the actual HUBNET client."""

import importlib.util
from copy import deepcopy
import json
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
def simulator(monkeypatch, flight_records):
    extra = []
    for i in range(3):
        row = deepcopy(flight_records[0])
        row["id"] = f"synthetic-page-{i}"
        extra.append(row)
    config.DATA_FILE.write_text(json.dumps(flight_records + extra), encoding="utf-8")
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


def test_monthly_file_keeps_unreadable_dates_and_rejects_bad_response(simulator):
    records = simulator.RECORDS
    records.append({**records[0], "id": "synthetic-bad-date", "FLT_DATE": "bad"})
    config.DATA_FILE.write_text(json.dumps(records), encoding="utf-8")
    from etl_trace import Trace
    with Trace(config.RESULTS_DIR / "etl-traces", "2026-08") as trace:
        assert hubnet_client.fetch_month("2026-08") == records
    source_logs = list(trace.directory.glob(trace.trace_id + "-source-*.jsonl"))
    assert len(source_logs) == 1
    events = [json.loads(line) for line in source_logs[0].read_text().splitlines()]
    assert events[-1]["status"] == "ok"
    assert any(e["operation"] == "source.file.read" and e["bytes"] > 0 for e in events)
    assert events[-1]["started_at_utc"] <= events[-1]["finished_at_utc"]
    for month, status in (("2026-09", 404), ("2026-8", 422)):
        with pytest.raises(httpx.HTTPStatusError) as caught:
            hubnet_client.fetch_month(month)
        assert caught.value.response.status_code == status
    simulator._state["scenario"] = "empty"
    with pytest.raises(hubnet_client.IncompleteResponseError):
        hubnet_client.fetch_month("2026-08")
    simulator._state["scenario"] = "malformed"
    with pytest.raises(ValueError):
        hubnet_client.fetch_month("2026-08")
