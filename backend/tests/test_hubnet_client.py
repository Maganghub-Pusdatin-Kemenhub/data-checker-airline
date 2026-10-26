import base64
from urllib.parse import parse_qs

import httpx
import pytest

import config
from ingest import hubnet_client


@pytest.fixture
def mock_hubnet(monkeypatch):
    """Exercise the real client setup and HTTP encoding with an in-memory transport."""
    real_client = httpx.Client

    def install(handler):
        def client_factory(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(httpx, "Client", client_factory)

    return install


def test_real_client_sends_auth_and_reads_all_pages(mock_hubnet):
    pages = []

    def respond(request):
        assert request.method == "POST"
        assert request.url.path.endswith("/nle-udara/get-data-pax-airlines")
        expected_auth = base64.b64encode(b"synthetic-user:synthetic-password").decode()
        assert request.headers["authorization"] == f"Basic {expected_auth}"
        body = parse_qs(request.content.decode())
        assert body["FLT_DATE"] == ["2026-08-01"]
        assert body["per_page"] == ["100"]
        page = int(body["page"][0])
        pages.append(page)
        return httpx.Response(200, json={
            "data": [{"id": f"synthetic-page-{page}"}],
            "pagination": {"last_page": 3},
        })

    mock_hubnet(respond)
    records = hubnet_client.fetch_pax("2026-08-01")
    assert pages == [1, 2, 3]
    assert [r["id"] for r in records] == [
        "synthetic-page-1", "synthetic-page-2", "synthetic-page-3",
    ]


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_http_errors_are_not_reported_as_success(mock_hubnet, status):
    mock_hubnet(lambda request: httpx.Response(status, json={"error": "synthetic failure"}))
    with pytest.raises(httpx.HTTPStatusError) as error:
        hubnet_client.fetch_pax("2026-08-01")
    assert error.value.response.status_code == status


def test_second_page_failure_does_not_return_partial_success(mock_hubnet):
    pages = []

    def respond(request):
        page = int(parse_qs(request.content.decode())["page"][0])
        pages.append(page)
        if page == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={
            "data": [{"id": "synthetic-first-page"}],
            "pagination": {"last_page": 2},
        })

    mock_hubnet(respond)
    with pytest.raises(httpx.HTTPStatusError):
        hubnet_client.fetch_pax("2026-08-01")
    assert pages == [1, 2]


def test_empty_response_is_an_empty_record_list(mock_hubnet):
    mock_hubnet(lambda request: httpx.Response(
        200, json={"data": [], "pagination": {"last_page": 1}}
    ))
    assert hubnet_client.fetch_pax("2026-08-01") == []


def test_timeout_is_propagated(mock_hubnet):
    def respond(request):
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    mock_hubnet(respond)
    with pytest.raises(httpx.ReadTimeout, match="synthetic timeout"):
        hubnet_client.fetch_pax("2026-08-01")


def test_malformed_json_is_not_silently_treated_as_empty(mock_hubnet):
    mock_hubnet(lambda request: httpx.Response(200, content=b"not-json"))
    with pytest.raises(ValueError):
        hubnet_client.fetch_pax("2026-08-01")


@pytest.mark.parametrize(("user", "password"), [("", "test"), ("test", ""), ("", "")])
def test_missing_credentials_fail_before_network_access(monkeypatch, user, password):
    monkeypatch.setattr(config, "HUBNET_USER", user)
    monkeypatch.setattr(config, "HUBNET_PASS", password)
    with pytest.raises(RuntimeError, match="Kredensial"):
        hubnet_client._client()


def test_range_keeps_requested_date_order(monkeypatch):
    requested = []

    def fetch(date):
        requested.append(date)
        return [{"date": date}]

    monkeypatch.setattr(hubnet_client, "fetch_pax", fetch)
    assert hubnet_client.fetch_range(["2026-08-01", "2026-08-02"]) == [
        {"date": "2026-08-01"}, {"date": "2026-08-02"},
    ]
    assert requested == ["2026-08-01", "2026-08-02"]


def test_missing_pagination_metadata_is_not_reported_as_complete(mock_hubnet):
    """Tanpa metadata halaman, berhenti di halaman 1 tidak boleh tampak utuh."""
    mock_hubnet(lambda request: httpx.Response(200, json={"data": [{"id": "satu"}]}))
    with pytest.raises(hubnet_client.ResponsTidakLengkap, match="pagination"):
        hubnet_client.fetch_pax("2026-08-01")


@pytest.mark.parametrize("nilai", [None, 0, -2, "bukan-angka", True, False, 1.5])
def test_invalid_last_page_is_rejected(mock_hubnet, nilai):
    mock_hubnet(lambda request: httpx.Response(
        200, json={"data": [], "pagination": {"last_page": nilai}}
    ))
    with pytest.raises(hubnet_client.ResponsTidakLengkap, match="last_page"):
        hubnet_client.fetch_pax("2026-08-01")


def test_response_without_data_list_is_rejected(mock_hubnet):
    mock_hubnet(lambda request: httpx.Response(200, json={"pagination": {"last_page": 1}}))
    with pytest.raises(hubnet_client.ResponsTidakLengkap, match="daftar data"):
        hubnet_client.fetch_pax("2026-08-01")


@pytest.mark.parametrize("changed_last_page", [1, 2, 4])
def test_pagination_change_rejected(mock_hubnet, changed_last_page):
    pages = []
    def respond(request):
        page = int(parse_qs(request.content.decode())["page"][0])
        pages.append(page)
        return httpx.Response(200, json={
            "data": [{"id": f"synthetic-page-{page}"}],
            "pagination": {"last_page": 3 if page == 1 else changed_last_page},
        })
    mock_hubnet(respond)
    with pytest.raises(hubnet_client.ResponsTidakLengkap):
        hubnet_client.fetch_pax("2026-08-01")
    assert pages == [1, 2]
