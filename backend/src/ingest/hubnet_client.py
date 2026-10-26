"""Klien HUBNET untuk endpoint penerimaan data penumpang (spec bagian 3.4).

Tidak dipanggil selama pengembangan karena kredensial belum tersedia.
"""

import config

PAGE_SIZE = 100


class ResponsTidakLengkap(RuntimeError):
    """Respons tidak cukup untuk menyatakan pengambilan seluruh halaman berhasil.

    Dipakai supaya halaman yang gagal, atau respons yang tidak menyatakan jumlah
    halaman, tidak pernah dilaporkan sebagai pengambilan lengkap.
    """


def _client():
    import httpx

    if not config.HUBNET_USER or not config.HUBNET_PASS:
        raise RuntimeError("Kredensial HUBNET belum diisi di backend/.env (HUBNET_USER, HUBNET_PASS).")
    return httpx.Client(
        base_url=config.HUBNET_BASE_URL,
        auth=(config.HUBNET_USER, config.HUBNET_PASS),
        timeout=60,
    )


def _halaman_terakhir(payload, page):
    """Jumlah halaman dari respons, atau ResponsTidakLengkap bila tidak terbaca.

    Tanpa angka ini, kelengkapan pengambilan tidak dapat dibuktikan: berhenti
    di halaman pertama akan tampak seperti hasil yang utuh.
    """
    pagination = payload.get("pagination")
    if not isinstance(pagination, dict):
        raise ResponsTidakLengkap(
            f"Halaman {page} tidak memuat metadata pagination; kelengkapan pengambilan tidak terbukti."
        )
    nilai = pagination.get("last_page")
    if isinstance(nilai, bool) or not isinstance(nilai, (int, str)):
        raise ResponsTidakLengkap(
            f"Halaman {page} memuat last_page yang bukan bilangan bulat: {nilai!r}."
        )
    try:
        last_page = int(nilai)
    except (TypeError, ValueError):
        raise ResponsTidakLengkap(
            f"Halaman {page} memuat last_page yang tidak sah: {nilai!r}."
        )
    if last_page < 1:
        raise ResponsTidakLengkap(
            f"Halaman {page} memuat last_page kurang dari 1: {last_page}."
        )
    return last_page


def fetch_pax(flt_date):
    """Ambil seluruh record pax untuk satu tanggal (yyyy-mm-dd), dengan paginasi."""
    records = []
    page = 1
    expected_last_page = None
    with _client() as client:
        while True:
            resp = client.post(
                "/nle-udara/get-data-pax-airlines",
                data={"FLT_DATE": flt_date, "page": page, "per_page": PAGE_SIZE},
            )
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data")
            if not isinstance(data, list):
                raise ResponsTidakLengkap(
                    f"Halaman {page} tidak memuat daftar data."
                )
            last_page = _halaman_terakhir(payload, page)
            if expected_last_page is None:
                expected_last_page = last_page
            elif last_page != expected_last_page:
                raise ResponsTidakLengkap(
                    f"Jumlah halaman berubah dari {expected_last_page} menjadi {last_page} "
                    f"pada halaman {page}; hasil tidak dianggap lengkap."
                )
            records.extend(data)
            if page == expected_last_page:
                break
            page += 1
    return records


def fetch_range(dates):
    """Ambil beberapa tanggal sekaligus."""
    out = []
    for d in dates:
        out.extend(fetch_pax(d))
    return out
