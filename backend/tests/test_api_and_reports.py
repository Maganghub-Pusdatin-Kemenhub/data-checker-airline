import json

import pytest

import config
from services import check_service, report_service


@pytest.mark.parametrize("endpoint", [
    "/api/kpis", "/api/metrics", "/api/trends", "/api/daily",
    "/api/findings", "/api/scorecard", "/api/insights", "/api/runs/status",
])
def test_read_endpoints_return_json_from_synthetic_run(client, endpoint):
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
    assert set(page) == {"rows", "total", "offset", "limit", "pages"}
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
    assert page["limit"] == 200
    assert len(page["rows"]) == 5


def test_invalid_integer_query_is_rejected(client):
    assert client.get("/api/findings?limit=not-an-integer").status_code == 422


def test_api_source_is_rejected_until_explicitly_enabled(client):
    assert client.post("/api/runs?source=hubnet").status_code == 400
    assert check_service.status()["running"] is False


def test_second_run_is_rejected_while_first_is_running(client):
    assert check_service.begin_run()
    assert client.post("/api/runs").status_code == 409
    assert check_service.status()["running"] is True


def test_manual_run_uses_real_pipeline_and_finishes_status(client):
    response = client.post("/api/runs")
    assert response.status_code == 200
    assert response.json()["kpis"]["total"] == 6
    status = client.get("/api/runs/status").json()
    assert status["running"] is False
    assert status["pct"] == 100
    assert status["run_id"] == response.json()["run_id"]


def test_failed_manual_run_releases_lock_and_keeps_public_result(client, monkeypatch):
    previous = (config.RESULTS_DIR / "latest.json").read_bytes()

    def fail(**kwargs):
        raise ValueError("synthetic run failure")

    monkeypatch.setattr(check_service, "run_check", fail)
    assert client.post("/api/runs").status_code == 500
    status = client.get("/api/runs/status").json()
    assert status["running"] is False
    assert "synthetic run failure" in status["error"]
    assert (config.RESULTS_DIR / "latest.json").read_bytes() == previous


def test_missing_results_return_empty_reports_without_fake_scores():
    assert report_service.kpis() == {}
    assert report_service.metrics() == {}
    assert report_service.scorecard() == []
    assert report_service.findings()["total"] == 0


@pytest.mark.regression
def test_unavailable_metrics_are_serializable_api_values(client, make_record):
    row = make_record(DISTANCE=None, PCF=None, AIRCRAFT_HOUR=None,
                      PASSENGER_SEAT=None, PASSENGER=None, PASSENGER_DETAIL=None)
    config.DATA_FILE.write_text(json.dumps([row]), encoding="utf-8")
    check_service.run_check()
    response = client.get("/api/metrics")
    assert response.status_code == 200, "Unavailable metrics must not make JSON serialization fail"
    assert response.json()["kesesuaian"] is None
    assert response.json()["kewajaran"] is None
