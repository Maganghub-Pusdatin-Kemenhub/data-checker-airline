"""Simulator HUBNET untuk pengembangan. BUKAN HUBNET asli dan bukan sumber produksi.

Tujuan: menguji `backend/src/ingest/hubnet_client.py` lewat HTTP nyata tanpa
kredensial dan tanpa akses ke server Kementerian Perhubungan.

Bukti yang dipakai (bukan tebakan):
  - metode dan path `POST /nle-udara/get-data-pax-airlines`: hubnet_client.py
  - Basic Auth: hubnet_client.py dan pedoman integrasi v7.1 bagian 3.4
  - parameter `FLT_DATE` wajib, `page`, `per_page` maksimum 100: pedoman 3.4

Asumsi simulasi yang BELUM terbukti terhadap HUBNET asli:
  - bentuk respons `{"data": [...], "pagination": {"last_page": n}}`;
  - ejaan field `PASSENGER`, `PASSENGER_SEAT`, `PASSENGER_DETAIL` (pedoman v6.0
    membetulkan ejaan lama; respons API belum pernah dilihat);
  - `FLT_DATE` per tanggal, sedangkan rancangan memakai satu bulan per panggilan;
  - perilaku HUBNET saat kredensial ditolak, halaman gagal, atau data kosong.

Data di dalam simulator ini SINTAKTIS BERSIH dan hanya untuk menguji lalu
lintas HTTP (pagination, autentikasi, kegagalan). Data ini bukan bahan uji
aturan mutu; jangan memakai angkanya sebagai hasil pemeriksaan.

Menjalankan:
    python backend/dev/fake_hubnet.py
    python backend/dev/fake_hubnet.py --port 8101 --scenario fail_page2

Kredensial simulasi bawaan: `simulasi` / `simulasi` (dapat ditimpa lewat
FAKE_HUBNET_USER dan FAKE_HUBNET_PASS). Skenario `slow` menunggu 65 detik
sebelum menjawab; ubah lewat FAKE_HUBNET_DELAY bila perlu.

Skenario: ok, empty, unauthorized, fail_page2, slow, no_pagination, malformed.
Skenario juga dapat diganti tanpa menghentikan proses: POST /_scenario/empty

FLT_DATE menyaring data sebelum pagination. Fixture tetap 230 rekaman buatan
yang tersebar pada Agustus 2026; tanggal di luar fixture menghasilkan data
kosong. Untuk menguji beberapa halaman pada satu hari, tes memakai per_page=3;
fail_page2 hanya aktif bila halaman kedua benar-benar diminta.

Catatan lingkungan: bila mesin memakai proxy HTTP, arahkan NO_PROXY ke
127.0.0.1 agar permintaan lokal tidak melewati proxy.
"""

import argparse
import asyncio
from datetime import date
import math
import os
import secrets
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

PER_PAGE_MAX = 100
JUMLAH_RECORD = 230
SKENARIO = {
    "ok", "empty", "unauthorized", "fail_page2", "slow", "no_pagination", "malformed",
}

app = FastAPI(title="Simulator HUBNET (pengembangan)", version="0.1")
security = HTTPBasic(auto_error=False)
_state = {"scenario": os.environ.get("FAKE_HUBNET_SCENARIO", "ok")}


def _records():
    """Data sintetis berlabel simulasi: 230 baris, satu maskapai fiktif ZX."""
    out = []
    for i in range(JUMLAH_RECORD):
        hari = i % 31 + 1
        out.append({
            "id": f"sim-{i:04d}",
            "ref_id": str(1785600000000 + i * 1000),
            "airlines_id": "ZX",
            "FLT_NUMBER": f"ZX{100 + i}",
            "FLT_DATE": f"2026-08-{hari:02d}T00:00:00.000",
            "ORI": "CGK",
            "DEST": "SUB",
            "DISTANCE": 700.0,
            "AIRCRAFT_HOUR": "01:30",
            "PCF": 100.0,
            "IS_INTERNATIONAL": 0.0,
            "PASSENGER_SEAT": 180,
            "PASSENGER": 100,
            "PASSENGER_DETAIL": [
                {"NATIONALITY": "ID", "PAX_NATIONALITY": 80},
                {"NATIONALITY": "SG", "PAX_NATIONALITY": 20},
            ],
        })
    return out


RECORDS = _records()


def _cek_kredensial(cred: HTTPBasicCredentials | None = Depends(security)):
    user = os.environ.get("FAKE_HUBNET_USER", "simulasi")
    password = os.environ.get("FAKE_HUBNET_PASS", "simulasi")
    if cred is None:
        raise HTTPException(
            status_code=401,
            detail="Kredensial simulasi diperlukan.",
            headers={"WWW-Authenticate": "Basic"},
        )
    cocok = secrets.compare_digest(cred.username, user) and secrets.compare_digest(
        cred.password, password
    )
    if not cocok:
        raise HTTPException(
            status_code=401,
            detail="Kredensial simulasi ditolak.",
            headers={"WWW-Authenticate": "Basic"},
        )


def _angka(form, nama, bawaan):
    nilai = form.get(nama, [str(bawaan)])[0]
    try:
        return int(nilai)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{nama} harus bilangan bulat.")


@app.get("/")
def status():
    """Penanda simulator hidup; bukan bagian dari kontrak HUBNET."""
    return {
        "simulator": True,
        "catatan": "Simulator pengembangan, bukan HUBNET asli.",
        "scenario": _state["scenario"],
        "records": len(RECORDS),
    }


@app.post("/_scenario/{nama}")
def ganti_skenario(nama: str):
    """Alat pengembangan: ganti skenario tanpa menghentikan proses."""
    if nama not in SKENARIO:
        raise HTTPException(status_code=400, detail=f"Skenario tidak dikenal: {nama}")
    _state["scenario"] = nama
    return {"scenario": nama}


@app.post("/nle-udara/get-data-pax-airlines")
async def get_data_pax(request: Request, _=Depends(_cek_kredensial)):
    """Meniru endpoint penerimaan data penumpang sesuai bagian 3.4 pedoman v7.1."""
    skenario = _state["scenario"]

    if skenario == "unauthorized":
        raise HTTPException(status_code=401, detail="Kredensial ditolak (skenario simulasi).")
    if skenario == "slow":
        await asyncio.sleep(float(os.environ.get("FAKE_HUBNET_DELAY", "65")))
    if skenario == "malformed":
        return PlainTextResponse("bukan-json", status_code=200)

    form = parse_qs((await request.body()).decode("utf-8"))
    if not form.get("FLT_DATE", [""])[0].strip():
        raise HTTPException(status_code=400, detail="FLT_DATE wajib diisi.")
    requested_date = form["FLT_DATE"][0].strip()
    try:
        if date.fromisoformat(requested_date).isoformat() != requested_date:
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=400, detail="FLT_DATE harus tanggal sah YYYY-MM-DD.")
    page = _angka(form, "page", 1)
    per_page = _angka(form, "per_page", PER_PAGE_MAX)
    if page < 1:
        raise HTTPException(status_code=400, detail="page minimal 1.")
    if not 1 <= per_page <= PER_PAGE_MAX:
        raise HTTPException(status_code=400, detail=f"per_page 1 sampai {PER_PAGE_MAX}.")

    if skenario == "fail_page2" and page == 2:
        raise HTTPException(status_code=503, detail="Halaman 2 gagal (skenario simulasi).")

    data = [] if skenario == "empty" else [
        record for record in RECORDS if record["FLT_DATE"][:10] == requested_date
    ]
    last_page = max(1, math.ceil(len(data) / per_page))
    potong = data[(page - 1) * per_page: page * per_page]

    if skenario == "no_pagination":
        # Meniru server yang tidak mengirim metadata halaman. Klien harus
        # memperlakukan ini sebagai kegagalan, bukan pengambilan lengkap.
        return {"data": potong}

    return {
        "data": potong,
        "pagination": {
            "current_page": page,
            "last_page": last_page,
            "per_page": per_page,
            "total": len(data),
        },
    }


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description="Simulator HUBNET untuk pengembangan.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--scenario", choices=sorted(SKENARIO), default=None)
    args = parser.parse_args()
    if args.scenario:
        _state["scenario"] = args.scenario
    print(f"Simulator HUBNET di http://{args.host}:{args.port} skenario={_state['scenario']}")
    print("Kredensial simulasi: lihat FAKE_HUBNET_USER / FAKE_HUBNET_PASS "
          "(bawaan: simulasi / simulasi).")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
