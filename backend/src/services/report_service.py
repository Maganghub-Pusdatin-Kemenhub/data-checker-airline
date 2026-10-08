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
        kelengkapan=("kelengkapan", "mean"), konsistensi=("konsistensi", "mean"),
    ).reset_index().rename(columns={"kunci": "tanggal"}).round(1)
    return agg.to_dict("records")


def findings(status=None, airline=None, limit=200):
    run = _latest()
    if not run:
        return []
    out = []
    for f in run.get("findings", []):
        if status and status not in ("all", "") and f["status"].lower() != status.lower():
            continue
        if airline and airline not in ("", "Semua Maskapai") and f["airline"] != airline:
            continue
        parts = f["title"].split(" - ")
        out.append({
            "title": f.get("title", ""),
            "flight_number": parts[0],
            "flt_date": f.get("flt_date", ""),
            "airline": f["airline"],
            "route": f["route"],
            "status": f["status"],
            "detail": f["detail"],
        })
        if len(out) >= limit:
            break
    return out


def scorecard():
    run = _latest()
    return run.get("scorecard", []) if run else []
