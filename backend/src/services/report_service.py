import pandas as pd

from domain.scorecard import metric_percentage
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
        total=("total", "sum"), pax=("pax", "sum"), lengkap=("lengkap", "sum"),
        tidak_lengkap=("tidak_lengkap", "sum"), valid=("valid", "sum"),
        tidak_sesuai=("tidak_sesuai", "sum"), warning=("warning", "sum"),
        duplikat=("duplikat", "sum"),
    )
    metrik = ("kelengkapan", "kesesuaian", "kewajaran", "keunikan")
    hitungan = {}
    for row, key in zip(daily, df["kunci"]):
        bucket = hitungan.setdefault(key, {
            "counts": {name: {"passed": 0, "eligible": 0} for name in metrik},
            "missing": set(),
        })
        per_row = row.get("metric_counts")
        for name in metrik:
            count = per_row.get(name) if isinstance(per_row, dict) else None
            if not isinstance(count, dict) or "passed" not in count or "eligible" not in count:
                bucket["missing"].add(name)
                continue
            bucket["counts"][name]["passed"] += int(count["passed"])
            bucket["counts"][name]["eligible"] += int(count["eligible"])

    agg = agg.reset_index().rename(columns={"kunci": "tanggal"}).round(1)
    records = agg.to_dict("records")
    for row in records:
        bucket = hitungan[row["tanggal"]]
        row["metric_counts"] = {}
        for name in metrik:
            if name in bucket["missing"]:
                row["metric_counts"][name] = None
                row[name] = None
                continue
            count = bucket["counts"][name]
            row["metric_counts"][name] = count
            row[name] = metric_percentage(count)
    return records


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


def findings(mark=None, airline=None, q=None, from_date=None, to_date=None, offset=0, limit=25):
    """Satu halaman temuan: filter lebih dulu, potong belakangan.

    Filter (mark, maskapai, rentang tanggal, pencarian) dijalankan atas daftar
    lengkap, jadi `total` adalah angka sebenarnya, bukan sampel. `mark` adalah
    nilai penanda: lengkap, tidak-lengkap, valid, tidak-sesuai, warning.
    Tab valid membaca daftar valid_rows (LENGKAP dan penanda isi Valid).
    Daftar masalah kini juga memuat baris tercatat ganda; tiap baris membawa
    blok `teknis` (nilai kiriman apa adanya) dan `dup` (rincian kiriman ganda)
    untuk panel detail.
    """
    run = _latest()
    if not run:
        return {"rows": [], "total": 0, "offset": 0, "limit": limit, "pages": 0}
    limit = max(1, min(int(limit or 25), 200))
    offset = max(0, int(offset or 0))
    source = run.get("valid_rows", []) if mark == "valid" else run.get("findings", [])
    # Pencarian bebas: pencocokan bagian teks pada judul, rute, dan kode
    # maskapai; dijalankan sebelum dipotong supaya total tetap sebenarnya.
    ql = (q or "").strip().lower()
    out = []
    for f in source:
        if mark == "lengkap" and not f.get("lengkap"):
            continue
        if mark == "tidak-lengkap" and f.get("lengkap"):
            continue
        if mark == "tidak-sesuai" and f.get("isi") != "Tidak Sesuai":
            continue
        if mark == "warning" and f.get("isi") != "Warning":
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
        row = {
            "title": f.get("title", ""),
            "flt_date": tgl,
            "airline": f["airline"],
            "route": f["route"],
            "lengkap": bool(f.get("lengkap", True)),
            "isi": f.get("isi", "Valid"),
            "detail": f["detail"],
            "flags": f.get("flags", []),
            "problems": f.get("problems", []),
        }
        if f.get("teknis"):
            row["teknis"] = f["teknis"]
        if f.get("dup"):
            row["dup"] = f["dup"]
        out.append(row)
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
