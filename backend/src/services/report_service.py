import pandas as pd

from domain.scorecard import metric_percentage
from db import read


def _latest(scopes=("global",), month=None, run_id=None, airline=None):
    return read.summary_report(scopes, month, run_id, airline)


def kpis(month=None, run_id=None):
    run = _latest(month=month, run_id=run_id)
    return run.get("kpis", {}) if run else {}


def metrics(month=None, run_id=None):
    run = _latest(month=month, run_id=run_id)
    return run.get("metrics", {}) if run else {}


def insights(month=None, run_id=None):
    run = _latest(month=month, run_id=run_id)
    return run.get("insights", []) if run else []


def trends(period="day", month=None, run_id=None):
    run = _latest(("day",), month=month, run_id=run_id)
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


def daily_by_airline(airline=None, month=None, run_id=None):
    """Deret harian satu maskapai (dipakai gauge, rincian skor, KPI, dan tren
    saat maskapai terpilih). Tanpa maskapai = deret harian gabungan."""
    scope = ("day_airline",) if airline and airline not in ALL_AIRLINES else ("day",)
    run = _latest(scope, month=month, run_id=run_id, airline=airline if scope == ("day_airline",) else None)
    if not run:
        return []
    if not airline or airline in ALL_AIRLINES:
        return run.get("daily", [])
    return [r for r in run.get("daily_by_airline", []) if r.get("airline") == airline]


def findings(mark=None, airline=None, q=None, from_date=None, to_date=None, offset=0, limit=25, **context):
    return read.findings(mark=mark, airline=airline, q=q, from_date=from_date,
                         to_date=to_date, offset=offset, limit=limit, **context)


def scorecard(month=None, run_id=None):
    run = _latest(("airline",), month=month, run_id=run_id)
    return run.get("scorecard", []) if run else []
