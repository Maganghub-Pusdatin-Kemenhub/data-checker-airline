from typing import Any, cast

import httpx

import config
from etl_trace import current, span

# --- ERRORS ---


class IncompleteResponseError(RuntimeError):
    pass


# --- HTTP CLIENT ---

# Function to create an authenticated HUBNET HTTP client, because credentials must exist before opening requests
def _client() -> httpx.Client:
    if not config.HUBNET_USER or not config.HUBNET_PASS:
        raise RuntimeError("Kredensial HUBNET belum diisi di backend/.env (HUBNET_USER, HUBNET_PASS).")
    return httpx.Client(
        base_url=config.HUBNET_BASE_URL,
        auth=(config.HUBNET_USER, config.HUBNET_PASS),
        timeout=60,                           # allow up to 60s for full monthly JSON payload transfer
    )


# Function to fetch one complete month of flight records from HUBNET, because partial months must never publish
def fetch_month(month: str) -> list[dict[str, Any]]:
    trace = current()
    headers: dict[str, str] = {"X-ETL-Trace-ID": trace.trace_id} if trace else {}
    with span("extract.http.client.open"):
        client = _client()
    try:
        # This part sends the POST request and reads the streamed HTTP response body
        with span("extract.http.request_headers"):
            request = client.build_request(
                "POST", "/nle-udara/get-data-pax-airlines", data={"month": month}, headers=headers,
            )
            response = client.send(request, stream=True)
        try:
            with span("extract.http.status"):
                response.raise_for_status()
            with span("extract.http.body") as info:
                response.read()
                info["bytes"] = len(response.content)
            with span("extract.json.decode"):
                raw: Any = response.json()

            # This part verifies the response is a non-empty JSON array of objects
            with span("extract.source.shape") as info:
                if not isinstance(raw, list) or not raw:
                    raise IncompleteResponseError("Berkas bulanan harus berupa array objek yang tidak kosong.")
                raw_list = cast(list[Any], raw)
                records: list[dict[str, Any]] = [cast(dict[str, Any], r) for r in raw_list if isinstance(r, dict)]
                if len(records) != len(raw_list):
                    raise IncompleteResponseError("Berkas bulanan harus berupa array objek yang tidak kosong.")
                info["count"] = len(records)
            return records
        finally:
            with span("extract.http.response.close"):
                response.close()
    finally:
        with span("extract.http.client.close"):
            client.close()
