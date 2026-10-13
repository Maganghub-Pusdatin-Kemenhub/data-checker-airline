import pandas as pd

from storage import load_latest


def _latest():
    return load_latest()


def kpis():
    run = _latest()
    return run.get("kpis", {}) if run else {}


def metrics():
    run = _latest()
    return run.get("metrics", {}) if run else {}


def insights():
    run = _latest()
    return run.get("insights", []) if run else []


def trends(period="day"):
    run = _latest()
    daily = run.get("daily", []) if run else []
    if period == "day" or not daily:
        return daily
    df = pd.DataFrame(daily)
    df["tanggal"] = pd.to_datetime(df["tanggal"])
    if period == "week":
        df["kunci"] = df["tanggal"].dt.to_period("W").astype(str)
    elif period == "month":
        df["kunci"] = df["tanggal"].dt.to_period("M").astype(str)
    else:
        return daily
    agg = df.groupby("kunci").agg(
        total=("total", "sum"), pax=("pax", "sum"), valid=("valid", "sum"),
        warning=("warning", "sum"), invalid=("invalid", "sum"), duplikat=("duplikat", "sum"),
    )
    # Metrik persen dirata-rata berbobot jumlah record per hari (cara hitung
    # yang sama seperti frontend); hari tanpa nilai metrik (null) terabaikan,
    # bukan dianggap 0.
    for col in ("kelengkapan", "validitas", "keunikan", "konsistensi"):
        w = df["total"].where(df[col].notna(), 0)
        num = (df[col].fillna(0) * w).groupby(df["kunci"]).sum()
        den = w.groupby(df["kunci"]).sum().replace(0, float("nan"))
        agg[col] = num / den
    agg = agg.reset_index().rename(columns={"kunci": "tanggal"}).round(1)
    return agg.to_dict("records")


ALL_AIRLINES = ("", "Semua Maskapai")


def daily_by_airline(airline=None):
    """Deret harian satu maskapai (dipakai gauge, rincian skor, KPI, dan tren
    saat maskapai terpilih). Tanpa maskapai = deret harian gabungan."""
    run = _latest()
    if not run:
        return []
    if not airline or airline in ALL_AIRLINES:
        return run.get("daily", [])
    return [r for r in run.get("daily_by_airline", []) if r.get("airline") == airline]


def findings(status=None, airline=None, q=None, from_date=None, to_date=None, offset=0, limit=25):
    """Satu halaman temuan: filter lebih dulu, potong belakangan.

    Filter (status, maskapai, rentang tanggal) dijalankan atas daftar lengkap,
    jadi `total` adalah angka sebenarnya, bukan jumlah potongan sampel. Paging
    murni server-side; klien hanya menerima baris halaman yang diminta.
    """
    run = _latest()
    if not run:
        return {"rows": [], "total": 0, "offset": 0, "limit": limit, "pages": 0}
    limit = max(1, min(int(limit or 25), 200))
    offset = max(0, int(offset or 0))
    # Tab Valid menelusuri baris bersih dari daftar valid_rows; tab lain
    # tetap membaca daftar masalah. Filter dan paging sama persis.
    source = run.get("valid_rows", []) if status == "valid" else run.get("findings", [])
    # Pencarian bebas: pencocokan bagian teks pada judul, rute, dan kode
    # maskapai; dijalankan sebelum dipotong supaya total tetap sebenarnya.
    ql = (q or "").strip().lower()
    out = []
    for f in source:
        if status and status not in ("all", "") and f["status"].lower() != status.lower():
            continue
        if airline and airline not in ALL_AIRLINES and f["airline"] != airline:
            continue
        if ql and ql not in f.get("title", "").lower() \
                and ql not in f.get("route", "").lower() \
                and ql not in f.get("airline", "").lower():
            continue
        tgl = f.get("flt_date", "")
        if from_date and tgl and tgl < from_date:
            continue
        if to_date and tgl and tgl > to_date:
            continue
        out.append({
            "title": f.get("title", ""),
            "flt_date": tgl,
            "airline": f["airline"],
            "route": f["route"],
            "status": f["status"],
            "detail": f["detail"],
            "flags": f.get("flags", []),
            "problems": f.get("problems", []),
        })
    total = len(out)
    if total and offset >= total:
        offset = max(0, total - limit)  # offset lewat batas: pakai halaman terakhir
    return {
        "rows": out[offset:offset + limit],
        "total": total,
        "offset": min(offset, total),
        "limit": limit,
        "pages": (total + limit - 1) // limit if total else 0,
    }


def scorecard():
    run = _latest()
    return run.get("scorecard", []) if run else []
