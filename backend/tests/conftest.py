"""Synthetic inputs and isolated runtime paths; never use the office export."""

from copy import deepcopy
import json
import os
from pathlib import Path

import httpx
import pandas as pd
import pytest

import config
from db import connection
from domain import labels, spec_rules


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text(
        "<!doctype html><title>Synthetic dashboard</title>", encoding="utf-8"
    )
    # Compatibility defaults: retiring a file-setting must not break domain tests.
    monkeypatch.setattr(config, "DATA_FILE", tmp_path / "source.json", raising=False)
    monkeypatch.setattr(config, "RESULTS_DIR", tmp_path / "results", raising=False)
    monkeypatch.setattr(config, "FRONTEND_DIR", frontend, raising=False)
    monkeypatch.setattr(config, "SNAPSHOT_PATH", frontend / "snapshot.js", raising=False)
    monkeypatch.setattr(config, "HUBNET_BASE_URL", "https://hubnet.test/backend/api", raising=False)
    monkeypatch.setattr(config, "HUBNET_USER", "synthetic-user", raising=False)
    monkeypatch.setattr(config, "HUBNET_PASS", "synthetic-password", raising=False)

    def forbid_real_http(self, request):
        raise AssertionError(
            "Real HTTP is disabled: use httpx.MockTransport or TestClient."
        )

    async def forbid_real_async_http(self, request):
        raise AssertionError(
            "Real HTTP is disabled: use httpx.MockTransport or TestClient."
        )

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbid_real_http)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbid_real_async_http)
    if os.environ.get("MYSQL_INTEGRATION") != "1":
        def forbid_real_mysql():
            raise AssertionError("Local MySQL requires the explicit MYSQL_INTEGRATION=1 opt-in.")
        monkeypatch.setattr(connection, "connect", forbid_real_mysql)


@pytest.fixture
def make_record():
    counter = 0

    def factory(**changes):
        nonlocal counter
        counter += 1
        row = {
            "id": f"synthetic-{counter:04d}",
            "ref_id": 1785542400000 + counter * 1000,
            "airlines_id": "ZX",
            "FLT_NUMBER": f"ZX{100 + counter}",
            "FLT_DATE": "2026-08-01",
            "ORI": "CGK", "DEST": "SUB",
            "DISTANCE": 700, "PCF": 100, "AIRCRAFT_HOUR": "01:30",
            "PASSENGER_SEAT": 180, "PASSENGER": 100, "IS_INTERNATIONAL": 0,
            "PASSENGER_DETAIL": [
                {"NATIONALITY": "ID", "PAX_NATIONALITY": 80},
                {"NATIONALITY": "SG", "PAX_NATIONALITY": 20},
            ],
        }
        row.update(deepcopy(changes))
        return row

    return factory


@pytest.fixture
def make_frame(make_record):
    def factory(records=None):
        df = pd.DataFrame(deepcopy(records if records is not None else [make_record()]))
        df["FLT_DATE"] = pd.to_datetime(df["FLT_DATE"], errors="coerce")
        return df

    return factory


@pytest.fixture
def evaluate(make_frame):
    def factory(records):
        df = make_frame(records)
        flags, nationality = spec_rules.evaluate(df)
        flags = labels.classify(flags)
        flags["DUP"] = labels.duplicate_mask(df)
        return df, flags, nationality

    return factory


@pytest.fixture
def flight_records():
    path = Path(__file__).parent / "fixtures" / "sample_records.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def flight_file(flight_records):
    config.DATA_FILE.write_text(
        json.dumps(flight_records, ensure_ascii=False), encoding="utf-8"
    )
    return config.DATA_FILE


@pytest.fixture
def classified_flights(flight_records, make_frame):
    df = make_frame(flight_records)
    flags, nationality = spec_rules.evaluate(df)
    flags = labels.classify(flags)
    flags["DUP"] = labels.duplicate_mask(df)
    return df, flags, nationality


@pytest.fixture
def saved_run(flight_file):
    from services import check_service

    return check_service.run_check(data_path=flight_file)
