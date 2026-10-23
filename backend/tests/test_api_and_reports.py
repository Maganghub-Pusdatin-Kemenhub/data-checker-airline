from contextlib import asynccontextmanager
from copy import deepcopy
import importlib

import pytest
from fastapi.testclient import TestClient

from services import check_service, report_service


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
        "run_id": "synthetic-api-report",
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
        "insights": ["Synthetic report for API tests"],
    }


@pytest.fixture(autouse=True)
def reset_run_status():
    check_service.end_run()
    yield
    check_service.end_run()


@pytest.fixture
def client(api_report, monkeypatch):
    """Test routes and report queries; startup and job execution have their own tests."""
    api_module = importlib.import_module("api.app")

    @asynccontextmanager
    async def request_only_lifespan(_app):
        yield

    monkeypatch.setattr(api_module.app.router, "lifespan_context", request_only_lifespan)
    monkeypatch.setattr(report_service, "_latest", lambda: api_report)
    monkeypatch.setattr(check_service, "run_check", lambda **kwargs: deepcopy(api_report))
    with TestClient(api_module.app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.mark.parametrize("endpoint", [
    "/api/kpis", "/api/metrics", "/api/trends", "/api/daily",
    "/api/findings", "/api/scorecard", "/api/insights", "/api/runs/status",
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
    assert client.post("/api/runs?source=not-a-real-source").status_code in (400, 422)
    assert check_service.status()["running"] is False


def test_busy_run_is_rejected_or_acknowledged_without_releasing_it(client):
    assert check_service.begin_run()
    assert client.post("/api/runs").status_code in (202, 409)
    assert check_service.status()["running"] is True


def test_manual_run_returns_a_run_reference_and_readable_status(client, api_report):
    response = client.post("/api/runs")
    assert response.status_code in (200, 202)
    assert response.json()["run_id"] == api_report["run_id"]
    status = client.get("/api/runs/status").json()
    assert isinstance(status["running"], bool)
    if not status["running"]:
        assert status["run_id"] == response.json()["run_id"]
        assert status.get("error") is None


def test_failed_manual_run_releases_lock_and_keeps_public_result(client, monkeypatch):
    previous = client.get("/api/kpis").json()

    def fail(**kwargs):
        raise ValueError("synthetic run failure")

    monkeypatch.setattr(check_service, "run_check", fail)
    assert 500 <= client.post("/api/runs").status_code < 600
    status = client.get("/api/runs/status").json()
    assert status["running"] is False
    assert status["error"]
    assert client.get("/api/kpis").json() == previous


def test_missing_results_return_empty_reports_without_fake_scores(client, api_report):
    api_report.clear()
    assert client.get("/api/kpis").json() == {}
    assert client.get("/api/metrics").json() == {}
    assert client.get("/api/scorecard").json() == []
    assert client.get("/api/findings").json()["total"] == 0


@pytest.mark.regression
def test_unavailable_metrics_are_serializable_api_values(client, api_report):
    api_report["metrics"].update(kesesuaian=None, kewajaran=None)
    response = client.get("/api/metrics")
    assert response.status_code == 200, "Unavailable metrics must not make JSON serialization fail"
    assert response.json()["kesesuaian"] is None
    assert response.json()["kewajaran"] is None
