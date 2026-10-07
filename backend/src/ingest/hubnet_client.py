"""Klien HUBNET untuk endpoint penerimaan data penumpang (spec bagian 3.4).

Tidak dipanggil selama pengembangan karena kredensial belum tersedia.
"""

import config

PAGE_SIZE = 100


def _client():
    import httpx

    if not config.HUBNET_USER or not config.HUBNET_PASS:
        raise RuntimeError("Kredensial HUBNET belum diisi di backend/.env (HUBNET_USER, HUBNET_PASS).")
    return httpx.Client(
        base_url=config.HUBNET_BASE_URL,
        auth=(config.HUBNET_USER, config.HUBNET_PASS),
        timeout=60,
    )


def fetch_pax(flt_date):
    """Ambil seluruh record pax untuk satu tanggal (yyyy-mm-dd), dengan paginasi."""
    records = []
    page = 1
    with _client() as client:
        while True:
            resp = client.post(
                "/nle-udara/get-data-pax-airlines",
                data={"FLT_DATE": flt_date, "page": page, "per_page": PAGE_SIZE},
            )
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data") or []
            records.extend(data)
            pagination = payload.get("pagination") or {}
            if page >= int(pagination.get("last_page") or 1):
                break
            page += 1
    return records


def fetch_range(dates):
    """Ambil beberapa tanggal sekaligus."""
    out = []
    for d in dates:
        out.extend(fetch_pax(d))
    return out
