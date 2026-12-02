from typing import Any, cast

import httpx

import config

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
    # This part sends the POST request and reads the streamed HTTP response body
    with (
        _client() as client,
        client.stream("POST", "/nle-udara/get-data-pax-airlines", data={"month": month}) as response,
    ):
        response.raise_for_status()
        response.read()
        raw: Any = response.json()

    # This part verifies the response is a non-empty JSON array of objects
    if not isinstance(raw, list) or not raw:
        raise IncompleteResponseError("Berkas bulanan harus berupa array objek yang tidak kosong.")
    raw_list = cast(list[Any], raw)
    records: list[dict[str, Any]] = [cast(dict[str, Any], r) for r in raw_list if isinstance(r, dict)]
    if len(records) != len(raw_list):
        raise IncompleteResponseError("Berkas bulanan harus berupa array objek yang tidak kosong.")
    return records
