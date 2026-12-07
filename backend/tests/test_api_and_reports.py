import importlib
import json
from datetime import date
from unittest.mock import MagicMock

import config
import httpx
import pytest
from store import db, read
from fastapi.testclient import TestClient


@pytest.fixture
def api_report(flight_records):
    """Synthetic read-side data, independent of checker execution and JSON storage."""
    markers = {
        "synthetic-valid": (True, "Valid", []),
        "synthetic-incomplete": (False, "Tidak Dinilai", ["MISS_DIST"]),
        "synthetic-format": (True, "Tidak Sesuai", ["FORMAT_NAT"]),
        "synthetic-warning": (True, "Warning", ["WARN_PCF_ZERO"]),
        "synthetic-duplicate-a": (True, "Valid", []),
        "synthetic-duplicate-b": (True, "Valid", []),
    }
    findings, valid_rows = [], []
    for record in flight_records:
        complete, content, flags = markers[record["id"]]
        row = {
            "title": record["FLT_NUMBER"] + " - synthetic",
            "flt_date": record["FLT_DATE"], "airline": record["airlines_id"],
            "route": record["ORI"] + "-" + record["DEST"],
            "lengkap": complete, "isi": content, "flags": flags,
            "detail": "Synthetic report fixture", "problems": ["Synthetic issue"] if flags else [],
            "teknis": {"id": record["id"]},
        }
        if record["id"].startswith("synthetic-duplicate-"):
            row["dup"] = {"jumlah": 2}
        (valid_rows if record["id"] == "synthetic-valid" else findings).append(row)
    return {
        "run_id": "00000000-0000-4000-8000-000000000001",
        "kpis": {
            "total": 6, "base": 4, "lengkap": 3, "tidak_lengkap": 1,
            "valid": 1, "tidak_sesuai": 1, "warning": 1, "duplikat": 2,
            "pax": 240, "periode": "2026-08", "total_findings": 5,
        },
        "metrics": {"kelengkapan": 75.0, "kesesuaian": 75.0, "kewajaran": 75.0,
                    "keunikan": 66.7, "skor": 72.9},
        "daily": [{"tanggal": "2026-08-01", "total": 2},
                  {"tanggal": "2026-08-02", "total": 4}],
        "daily_by_airline": [{"airline": "ZY", "tanggal": "2026-08-02", "total": 2}],
        "scorecard": [{"airline": "ZX", "flights": 4}, {"airline": "ZY", "flights": 2}],
        "findings": findings, "valid_rows": valid_rows,
    }


@pytest.fixture
def client(api_report, monkeypatch):
    """Exercise HTTP routes with an isolated read adapter, never local MySQL."""
    api_module = importlib.import_module("api.app")
    monkeypatch.setattr(read, "summary_report", lambda *args, **kwargs: api_report)
    monkeypatch.setattr(config, "SIMULATION_MODE", True)
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "synthetic-etl-token")
    state = {"running": False, "pct": 100, "fase": "Selesai",
             "run_id": api_report["run_id"], "error": None,
             "status": "published", "month": "2026-08"}
    monkeypatch.setattr(read, "run_status", lambda month=None, run_id=None: state.copy())
    monkeypatch.setattr(read, "months", lambda: {"months": [], "default_month": None})
    etl_requests = []

    def post_etl(month, run_id):
        etl_requests.append((month, run_id))
        return httpx.Response(202, json={
            "run_id": run_id, "month": month, "status": "running", "running": True,
            "pct": 5, "fase": "Memulai pemeriksaan", "error": None,
        })

    monkeypatch.setattr(api_module, "_post_etl_run", post_etl)
    api_module._test_etl_requests = etl_requests

    def synthetic_page(mark=None, airline=None, q=None, from_date=None, to_date=None, offset=0, limit=25, **context):
        """A small read-adapter stub; SQL filtering is checked with MySQL separately."""
        source = api_report.get("valid_rows", []) if mark == "valid" else api_report.get("findings", [])
        rows = [r for r in source if
                (not airline or airline == "Semua Maskapai" or r["airline"] == airline)
                and (not from_date or r["flt_date"] >= from_date)
                and (not to_date or r["flt_date"] <= to_date)
                and (not q or q.lower() in " ".join((r["title"], r["route"], r["airline"])).lower())
                and (mark != "lengkap" or r["lengkap"])
                and (mark != "tidak-lengkap" or not r["lengkap"])
                and (mark != "tidak-sesuai" or r["isi"] == "Tidak Sesuai")
                and (mark != "warning" or r["isi"] == "Warning")]
        limit = max(1, min(int(limit or 25), 200))
        offset = max(0, int(offset or 0))
        if rows and offset >= len(rows):
            offset = max(0, len(rows) - limit)
        return {"rows": rows[offset:offset + limit], "total": len(rows), "offset": offset,
                "limit": limit, "pages": (len(rows) + limit - 1) // limit if rows else 0}

    monkeypatch.setattr(read, "findings", synthetic_page)
    with TestClient(api_module.app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.mark.parametrize("endpoint", [
    "/api/months", "/api/daily", "/api/findings", "/api/runs/status",
])
def test_read_endpoints_return_json_from_synthetic_report(client, endpoint):
    response = client.get(endpoint)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() is not None


@pytest.mark.parametrize(("mark", "count"), [
    (None, 5), ("lengkap", 4), ("tidak-lengkap", 1),
    ("valid", 1), ("tidak-sesuai", 1), ("warning", 1),
])
def test_mark_filters_use_full_population_before_pagination(client, mark, count):
    params = {"limit": 1}
    if mark:
        params["mark"] = mark
    response = client.get("/api/findings", params=params)
    assert response.status_code == 200
    page = response.json()
    assert {"rows", "total", "offset", "limit", "pages"}.issubset(page)
    assert page["total"] == count
    assert len(page["rows"]) == 1


def test_combined_search_airline_and_date_filter(client):
    page = client.get("/api/findings", params={
        "airline": "ZX", "q": "zx300", "from_date": "2026-08-02", "to_date": "2026-08-02",
    }).json()
    assert page["total"] == 2
    assert all(row["airline"] == "ZX" and "ZX300" in row["title"] for row in page["rows"])


@pytest.mark.parametrize("query", ["zy200", "cGk-SiN", "zY"])
def test_search_is_case_insensitive_over_supported_fields(client, query):
    page = client.get("/api/findings", params={"q": query}).json()
    assert page["total"] >= 1
    assert all(query.lower() in " ".join([r["title"], r["route"], r["airline"]]).lower()
               for r in page["rows"])


def test_pages_do_not_drop_or_repeat_findings(client):
    titles_and_ids = []
    for offset in (0, 2, 4):
        page = client.get("/api/findings", params={"limit": 2, "offset": offset}).json()
        assert page["total"] == 5
        assert page["pages"] == 3
        titles_and_ids.extend((r["title"], r.get("teknis", {}).get("id")) for r in page["rows"])
    assert len(titles_and_ids) == len(set(titles_and_ids)) == 5


def test_date_range_excludes_rows_outside_window(client):
    page = client.get("/api/findings", params={"to_date": "2026-08-01"}).json()
    assert page["total"] == 1
    assert page["rows"][0]["flt_date"] == "2026-08-01"


def test_unknown_airline_has_no_fabricated_rows(client):
    page = client.get("/api/findings", params={"airline": "NOT-A-TEST-AIRLINE"}).json()
    assert page["rows"] == []
    assert page["total"] == 0


def test_findings_preserve_both_markers_problems_and_duplicate_details(client):
    rows = client.get("/api/findings").json()["rows"]
    assert all({"lengkap", "isi", "problems", "flags"}.issubset(r) for r in rows)
    assert any(r.get("dup", {}).get("jumlah") == 2 for r in rows)


def test_airline_daily_endpoint_is_scoped(client):
    rows = client.get("/api/daily", params={"airline": "ZY"}).json()
    assert all(r["airline"] == "ZY" for r in rows)
    assert sum(r["total"] for r in rows) == 2


def test_pagination_bounds_are_clamped(client):
    page = client.get("/api/findings", params={"offset": -5, "limit": 10000}).json()
    assert page["offset"] == 0
    assert 0 < page["limit"] <= 10000
    assert len(page["rows"]) <= page["limit"]
    assert len(page["rows"]) == 5


def test_invalid_integer_query_is_rejected(client):
    assert client.get("/api/findings?limit=not-an-integer").status_code == 422


def test_unknown_source_is_rejected_without_starting_run(client):
    run_id = "00000000-0000-4000-8000-000000000001"
    assert client.post("/api/runs", params={"month": "2026-08", "run_id": run_id,
                                           "source": "not-a-real-source"}).status_code == 400
    for month in ("2026-13", "2026-8", "not-a-month"):
        assert client.post("/api/runs", params={"month": month, "run_id": run_id}).status_code == 422
    assert client.post("/api/runs", params={"month": "2026-08"}).status_code == 422
    assert client.get("/api/runs/status").json()["running"] is False


def test_busy_run_is_rejected_or_acknowledged_without_releasing_it(client, monkeypatch):
    api_module = importlib.import_module("api.app")
    monkeypatch.setattr(api_module, "_post_etl_run", lambda *a: httpx.Response(409, json={"detail": "busy"}))
    assert client.post("/api/runs", params={
        "month": "2026-08", "run_id": "00000000-0000-4000-8000-000000000001",
    }).status_code == 409


def test_manual_run_returns_a_run_reference_and_readable_status(client, api_report):
    response = client.post("/api/runs", params={
        "month": "2026-08", "run_id": api_report["run_id"],
    })
    assert response.status_code == 202
    assert response.json()["run_id"] == api_report["run_id"]
    api_module = importlib.import_module("api.app")
    assert api_module._test_etl_requests == [("2026-08", api_report["run_id"])]
    status = client.get("/api/runs/status").json()
    assert isinstance(status["running"], bool)
    assert status["status"] == "published"
    assert status["month"] == "2026-08"
    if not status["running"]:
        assert status["run_id"] == response.json()["run_id"]
        assert status.get("error") is None


def test_failed_manual_run_releases_lock_and_keeps_public_result(client, monkeypatch):
    previous = client.get("/api/overview", params={"month": "2026-08"}).json()

    def fail(*args, **kwargs):
        raise httpx.ConnectError("synthetic ETL connection failure")

    api_module = importlib.import_module("api.app")
    monkeypatch.setattr(api_module, "_post_etl_run", fail)
    response = client.post("/api/runs", params={
        "month": "2026-08", "run_id": "00000000-0000-4000-8000-000000000001",
    })
    assert response.status_code == 503
    assert client.get("/api/overview", params={"month": "2026-08"}).json() == previous


def test_simulation_mode_is_exposed_without_an_extra_endpoint(client):
    response = client.get("/api/months")
    assert response.status_code == 200
    assert response.json() == {"months": [], "default_month": None, "simulation_mode": True}


def test_run_trigger_is_disabled_outside_simulation(client, monkeypatch):
    monkeypatch.setattr(config, "SIMULATION_MODE", False)
    response = client.post("/api/runs", params={
        "month": "2026-08", "run_id": "00000000-0000-4000-8000-000000000001",
    })
    assert response.status_code == 403


def test_missing_etl_control_token_fails_closed(client, monkeypatch):
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "")
    response = client.post("/api/runs", params={
        "month": "2026-08", "run_id": "00000000-0000-4000-8000-000000000001",
    })
    assert response.status_code == 503


def test_manual_proxy_rejects_mismatched_etl_receipt(client, monkeypatch):
    api_module = importlib.import_module("api.app")
    monkeypatch.setattr(api_module, "_post_etl_run", lambda *a: httpx.Response(202, json={
        "run_id": "00000000-0000-4000-8000-000000000009", "month": "2026-08", "status": "running",
    }))
    response = client.post("/api/runs", params={
        "month": "2026-08", "run_id": "00000000-0000-4000-8000-000000000001",
    })
    assert response.status_code == 502


def test_manual_proxy_accepts_queued_etl_receipt(client, monkeypatch):
    api_module = importlib.import_module("api.app")
    run_id = "00000000-0000-4000-8000-000000000002"
    queued_payload = {
        "run_id": run_id, "month": "2026-08", "status": "queued",
        "running": True, "pct": 0, "fase": "Menunggu worker", "error": None, "result_available": False,
    }
    monkeypatch.setattr(api_module, "_post_etl_run", lambda *a: httpx.Response(202, json=queued_payload))
    response = client.post("/api/runs", params={"month": "2026-08", "run_id": run_id})
    assert response.status_code == 202
    assert response.json() == queued_payload


def test_etl_api_routes_auth_enqueue_and_readonly_status(monkeypatch):
    etl_module = importlib.import_module("api.etl")
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "etl-secret")
    run_id = "00000000-0000-4000-8000-000000000021"
    headers = {"Authorization": "Bearer etl-secret"}

    with TestClient(etl_module.app, raise_server_exceptions=False) as etl_client:
        wrong_headers = {"Authorization": "Bearer wrong"}
        assert etl_client.post("/runs", params={"month": "2026-08", "run_id": run_id}).status_code == 401
        assert etl_client.get(f"/runs/{run_id}").status_code == 401
        assert etl_client.post("/runs", params={"month": "2026-08", "run_id": run_id}, headers=wrong_headers).status_code == 401
        assert etl_client.get(f"/runs/{run_id}", headers=wrong_headers).status_code == 401

        monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "")
        assert etl_client.post("/runs", params={"month": "2026-08", "run_id": run_id}, headers=headers).status_code == 503
        assert etl_client.get(f"/runs/{run_id}", headers=headers).status_code == 503
        monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "etl-secret")

        queued_calls = []

        def fake_enqueue(month, rid, source="hubnet"):
            queued_calls.append((month, rid, source))
            return {
                "run_id": rid, "month": month.strftime("%Y-%m"), "status": "queued",
                "running": True, "pct": 0, "fase": "Menunggu worker", "error": None, "result_available": False,
            }

        monkeypatch.setattr(db, "enqueue_run", fake_enqueue)
        resp = etl_client.post("/runs", params={"month": "2026-08", "run_id": run_id}, headers=headers)
        assert resp.status_code == 202
        assert resp.json()["status"] == "queued"
        assert queued_calls == [(date(2026, 8, 1), run_id, "hubnet")]

        monkeypatch.setattr(db, "enqueue_run", lambda *a, **kw: {
            "run_id": run_id, "month": "2026-08", "status": "published",
            "running": False, "pct": 100, "fase": "Selesai", "error": None, "result_available": True,
        })
        done_resp = etl_client.post("/runs", params={"month": "2026-08", "run_id": run_id}, headers=headers)
        assert done_resp.status_code == 200
        assert done_resp.json()["status"] == "published"

        def busy_queue(*args, **kwargs):
            raise db.WorkerBusy("busy")

        monkeypatch.setattr(db, "enqueue_run", busy_queue)
        assert etl_client.post("/runs", params={"month": "2026-08", "run_id": run_id}, headers=headers).status_code == 409

        monkeypatch.setattr(read, "run_status", lambda month=None, run_id=None: {
            "run_id": run_id, "month": "2026-08", "status": "published",
            "running": False, "pct": 100, "fase": "Selesai", "error": None, "result_available": True,
        })
        status_resp = etl_client.get(f"/runs/{run_id}", headers=headers)
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "published"

        def missing_run(month=None, run_id=None):
            raise db.MissingReport("missing")

        monkeypatch.setattr(read, "run_status", missing_run)
        assert etl_client.get(f"/runs/{run_id}", headers=headers).status_code == 404


def test_run_status_can_read_one_exact_superseded_run(monkeypatch):
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor
    cursor.fetchone.side_effect = [
        (
            "00000000-0000-4000-8000-000000000001", date(2026, 8, 1),
            "superseded", "Selesai", 100, None, None,
        ),
    ]
    monkeypatch.setattr(read, "_connect", lambda: conn)
    status = read.run_status(run_id="00000000-0000-4000-8000-000000000001")
    assert status == {
        "run_id": "00000000-0000-4000-8000-000000000001",
        "month": "2026-08", "status": "superseded", "running": False,
        "pct": 100, "fase": "Selesai", "error": None, "result_available": True,
    }
    sql, params = cursor.execute.call_args_list[0].args
    assert "WHERE run_id=%s" in sql
    assert params == ("00000000-0000-4000-8000-000000000001",)
    conn.close.assert_called_once()


def test_run_status_exact_id_rejects_wrong_month_and_missing_id(monkeypatch):
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor
    cursor.fetchone.side_effect = [
        (
            "00000000-0000-4000-8000-000000000001", date(2026, 8, 1),
            "published", "Selesai", 100, None, None,
        ),
        None,
    ]
    monkeypatch.setattr(read, "_connect", lambda: conn)
    with pytest.raises(db.InvalidQuery, match="tidak cocok"):
        read.run_status(month="2026-09", run_id="00000000-0000-4000-8000-000000000001")
    with pytest.raises(db.MissingReport, match="Run tidak ditemukan"):
        read.run_status(run_id="00000000-0000-4000-8000-000000000003")


def test_run_status_month_only_keeps_legacy_boolean_and_adds_exact_state(monkeypatch):
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor
    cursor.fetchone.return_value = None
    monkeypatch.setattr(read, "_connect", lambda: conn)
    status = read.run_status(month="2026-08")
    assert status == {
        "running": False, "pct": 0, "fase": "", "run_id": None,
        "error": None, "status": None, "month": "2026-08", "result_available": False,
    }


def test_exact_dashboard_status_reads_mysql_adapter_without_etl_http(client, monkeypatch, api_report):
    monkeypatch.setattr(httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("offline")))
    response = client.get("/api/runs/status", params={"run_id": api_report["run_id"]})
    assert response.status_code == 200
    assert response.json()["run_id"] == api_report["run_id"]
    assert response.json()["status"] == "published"
    assert response.json()["month"] == "2026-08"


def test_missing_results_return_empty_reports_without_fake_scores(client, api_report):
    api_report.clear()
    assert client.get("/api/daily").json() == []
    assert client.get("/api/findings").json()["total"] == 0


@pytest.mark.regression
def test_unavailable_metrics_are_serializable_api_values(client, api_report):
    api_report["metrics"].update(kesesuaian=None, kewajaran=None)
    response = client.get("/api/overview", params={"month": "2026-08"})
    assert response.status_code == 200, "Unavailable metrics must not make JSON serialization fail"
    assert response.json()["metrics"]["kesesuaian"] is None
    assert response.json()["metrics"]["kewajaran"] is None


@pytest.fixture
def airline_api(monkeypatch):
    """Use the HTTP routes and SQL read adapter with scripted cursor results."""
    cursor = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor
    published = (
        "00000000-0000-4000-8000-000000000001", date(2026, 8, 1),
        None, "synthetic", None,
    )
    monkeypatch.setattr(read, "_connect", lambda: conn)
    with TestClient(importlib.import_module("api.app").app) as test_client:
        yield test_client, cursor, published


@pytest.mark.parametrize("code", ["ZX", "ZZ"])
def test_airline_overview_limits_the_response_to_scope_and_comparison(airline_api, code):
    client, cursor, published = airline_api
    fleet = {"kelengkapan": 90, "kesesuaian": 80, "kewajaran": 70, "keunikan": 60}
    scorecard = [{"airline": "ZX", "flights": 2}] if code == "ZX" else []
    cursor.fetchone.return_value = published
    cursor.fetchall.return_value = [
        ("global", {"metrics": {**fleet, "skor": 75, "metric_counts": {}},
                    "kpis": {"total": 12},
                    "scorecard": [{"airline": "OTHER", "flights": 10}]}),
        *(("airline", row) for row in scorecard),
    ]

    response = client.get("/api/overview", params={"month": "2026-08", "airline": code})

    assert response.status_code == 200
    assert response.json() == {
        "meta": {"run_id": published[0], "month": "2026-08",
                 "published_at": None, "source_stamp": "synthetic"},
        "scorecard": scorecard,
        "metrics": fleet,
    }
    sql, params = cursor.execute.call_args.args
    assert "scope='global' OR" in sql and "CAST(airline_code AS BINARY)" in sql
    assert params == (published[0], "global", "airline", code, code)


@pytest.mark.parametrize("code", ["", " ", "Semua Maskapai"])
def test_blank_or_global_airline_is_rejected_in_demo_requests(airline_api, code):
    client, cursor, published = airline_api
    params = {"month": "2026-08", "run_id": published[0], "airline": code}

    assert client.get("/api/overview", params=params).status_code == 422
    assert client.get("/api/flights/1", params=params).status_code == 422
    assert client.get("/api/findings", params={**params, "airline_view": "true"}).status_code == 422
    assert client.get("/api/findings", params={"airline_view": "true"}).status_code == 422
    cursor.execute.assert_not_called()


def test_airline_technical_list_omits_duplicate_members(airline_api):
    client, cursor, published = airline_api
    cursor.fetchone.side_effect = [published, (1,)]
    row = {"airline": "ZX", "teknis": {"id": "synthetic-a"}, "dup": {"jumlah": 2}}
    cursor.fetchall.return_value = [(3, json.dumps(row))]

    response = client.get("/api/findings", params={
        "month": "2026-08", "run_id": published[0], "airline": "ZX",
        "airline_view": "true", "view": "technical",
    })

    assert response.status_code == 200
    assert response.json()["rows"] == [{**row, "row_no": 3}]
    sql, params = cursor.execute.call_args.args
    assert "JSON_REMOVE(row_result,'$.dup.anggota')" in sql
    assert "CAST(airline_code AS BINARY)" in sql
    assert params[:3] == (published[0], "ZX", "ZX")


def test_airline_detail_outside_scope_returns_not_found(airline_api):
    client, cursor, published = airline_api
    cursor.fetchone.side_effect = [published, None]

    response = client.get("/api/flights/7", params={
        "month": "2026-08", "run_id": published[0], "airline": "ZX",
    })

    assert response.status_code == 404
    sql, params = cursor.execute.call_args.args
    assert "CAST(airline_code AS BINARY)" in sql
    assert params == (published[0], 7, "ZX", "ZX")


@pytest.mark.parametrize("same_airline", [1, 2])
def test_airline_detail_shows_members_only_for_a_verified_duplicate_group(airline_api, same_airline):
    client, cursor, published = airline_api
    members = [{"id": "synthetic-zx-1"},
               {"id": "synthetic-zx-2" if same_airline == 2 else "synthetic-zy-1"}]
    row = {"airline": "ZX", "teknis": {"id": members[0]["id"]},
           "dup": {"jumlah": len(members), "anggota": members}}
    cursor.fetchone.side_effect = [published, (json.dumps(row), "group"), (2, same_airline)]

    response = client.get("/api/flights/1", params={
        "month": "2026-08", "run_id": published[0], "airline": "ZX",
    })

    assert response.status_code == 200
    payload = response.json()
    assert payload["airline"] == "ZX" and payload["teknis"] == row["teknis"]
    assert payload["dup"] == (row["dup"] if same_airline == 2 else {"jumlah": 2})
    sql, params = cursor.execute.call_args.args
    assert "duplicate_group=%s" in sql
    assert params == ("ZX", "ZX", published[0], "group")


@pytest.mark.parametrize("path", ["/api/overview", "/api/findings", "/api/flights/1"])
def test_airline_reads_preserve_the_replaced_version_response(airline_api, path):
    client, cursor, published = airline_api
    cursor.fetchone.return_value = (*published[:-1], date(2026, 8, 2))
    params = {"month": "2026-08", "run_id": published[0], "airline": "ZX"}
    if path == "/api/findings":
        params["airline_view"] = "true"

    response = client.get(path, params=params)

    assert response.status_code == 410
    assert response.json()["code"] == "RESULT_REPLACED"
    cursor.execute.assert_called_once()


def test_large_json_responses_are_gzip_compressed(client):
    response = client.get("/api/findings", headers={"Accept-Encoding": "gzip"})

    assert response.status_code == 200
    assert response.headers.get("content-encoding") == "gzip"
    assert response.json()["total"] == 5
