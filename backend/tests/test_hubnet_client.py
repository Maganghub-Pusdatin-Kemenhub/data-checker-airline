import base64
from urllib.parse import parse_qs

import httpx
import pytest

import config
from ingest import hubnet_client


@pytest.fixture
def mock_hubnet(monkeypatch):
    """Install an in-memory httpx transport for HUBNET client unit checks."""
    real_client = httpx.Client

    def install(handler):
        def client_factory(**kwargs):
            return real_client(transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr(httpx, "Client", client_factory)

    return install


def test_fetch_month_sends_auth_and_parses_records(mock_hubnet):
    def respond(request):
        assert request.method == "POST"
        assert request.url.path.endswith("/nle-udara/get-data-pax-airlines")
        expected_auth = base64.b64encode(b"synthetic-user:synthetic-password").decode()
        assert request.headers["authorization"] == f"Basic {expected_auth}"
        assert parse_qs(request.content.decode()) == {"month": ["2026-08"]}
        return httpx.Response(200, json=[{"id": "synthetic-1"}])

    mock_hubnet(respond)
    assert hubnet_client.fetch_month("2026-08") == [{"id": "synthetic-1"}]


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_http_errors_are_not_reported_as_success(mock_hubnet, status):
    mock_hubnet(lambda request: httpx.Response(status, json={"error": "synthetic failure"}))
    with pytest.raises(httpx.HTTPStatusError) as error:
        hubnet_client.fetch_month("2026-08")
    assert error.value.response.status_code == status


@pytest.mark.parametrize("body", [[], {}, ["not-an-object"]])
def test_invalid_month_payload_raises_incomplete_response(mock_hubnet, body):
    mock_hubnet(lambda request: httpx.Response(200, json=body))
    with pytest.raises(hubnet_client.IncompleteResponseError):
        hubnet_client.fetch_month("2026-08")


def test_timeout_is_propagated(mock_hubnet):
    def respond(request):
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    mock_hubnet(respond)
    with pytest.raises(httpx.ReadTimeout, match="synthetic timeout"):
        hubnet_client.fetch_month("2026-08")


def test_malformed_json_is_not_silently_treated_as_empty(mock_hubnet):
    mock_hubnet(lambda request: httpx.Response(200, content=b"not-json"))
    with pytest.raises(ValueError):
        hubnet_client.fetch_month("2026-08")


@pytest.mark.parametrize(("user", "password"), [("", "test"), ("test", ""), ("", "")])
def test_missing_credentials_fail_before_network_access(monkeypatch, user, password):
    monkeypatch.setattr(config, "HUBNET_USER", user)
    monkeypatch.setattr(config, "HUBNET_PASS", password)
    with pytest.raises(RuntimeError, match="Kredensial"):
        hubnet_client._client()
