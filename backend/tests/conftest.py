"""Synthetic inputs and isolated runtime paths; never use the office export."""

from copy import deepcopy
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import mysql.connector
import pandas as pd
import pytest

import config
from store import db
from checker import rules


class _ScratchMySQL:
    def __init__(self, host, port, user, password):
        self.host, self.port, self.user, self.password = host, port, user, password
        self._run = uuid4().hex[:8]
        self._created = []

    def session(self, database=None):
        return mysql.connector.connect(
            host=self.host, port=self.port, user=self.user, password=self.password,
            database=database, autocommit=False, connection_timeout=5,
            charset="utf8mb4", collation="utf8mb4_bin", time_zone="+00:00",
            sql_mode="STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION",
        )

    def create(self, role, schemas=()):
        name = f"itest_{self._run}_{role}"
        conn = self.session()
        try:
            with conn.cursor() as cur:
                cur.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
                self._created.append(name)
                cur.execute(f"USE `{name}`")
                for path in schemas:
                    lines = [
                        line for line in path.read_text(encoding="utf-8").splitlines()
                        if not line.lstrip().startswith("--")
                    ]
                    for stmt in "\n".join(lines).split(";"):
                        if stmt.strip():
                            cur.execute(stmt)
            conn.commit()
        finally:
            conn.close()
        return name

    def cleanup(self):
        if not self._created:
            return
        conn = self.session()
        try:
            with conn.cursor() as cur:
                for name in reversed(self._created):  # drop only what this run made
                    cur.execute(f"DROP DATABASE IF EXISTS `{name}`")
            conn.commit()
        finally:
            conn.close()


@pytest.fixture
def scratch_mysql():
    if os.environ.get("MYSQL_INTEGRATION") != "1":
        pytest.skip("Opt-in: MYSQL_INTEGRATION=1")
    # Never fall back to app MYSQL_* env vars or a typo hits your dev db.
    client = _ScratchMySQL(
        host=os.environ["TEST_MYSQL_HOST"],
        port=int(os.environ.get("TEST_MYSQL_PORT", "3306")),
        user=os.environ.get("TEST_MYSQL_USER", "root"),
        password=os.environ.get("TEST_MYSQL_PASSWORD", ""),
    )
    try:
        yield client
    finally:
        client.cleanup()


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_FILE", tmp_path / "source.json", raising=False)
    monkeypatch.setattr(config, "RESULTS_DIR", tmp_path / "results", raising=False)
    monkeypatch.setattr(config, "HUBNET_BASE_URL", "https://hubnet.test/backend/api", raising=False)
    monkeypatch.setattr(config, "HUBNET_USER", "synthetic-user", raising=False)
    monkeypatch.setattr(config, "HUBNET_PASS", "synthetic-password", raising=False)
    monkeypatch.setattr(config, "_env_loaded", True, raising=False)
    monkeypatch.delenv("SOURCE_DB_DATABASE", raising=False)
    monkeypatch.delenv("DASHBOARD_DB_DATABASE", raising=False)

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
        def forbid_real_mysql(role: str = ""):
            raise AssertionError("Local MySQL requires the explicit MYSQL_INTEGRATION=1 opt-in.")
        monkeypatch.setattr(db, "connect", forbid_real_mysql)
    monkeypatch.setattr(db, "log_user", lambda *args, **kwargs: None)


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
        flags, nationality = rules.evaluate(df)
        flags = rules.classify(flags)
        flags["DUP"] = rules.duplicate_mask(df)
        flags["IS_FINDING"] = (~flags["LENGKAP"]) | flags["ISI"].ne("Valid") | flags["DUP"]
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
    flags, nationality = rules.evaluate(df)
    flags = rules.classify(flags)
    flags["DUP"] = rules.duplicate_mask(df)
    flags["IS_FINDING"] = (~flags["LENGKAP"]) | flags["ISI"].ne("Valid") | flags["DUP"]
    return df, flags, nationality
