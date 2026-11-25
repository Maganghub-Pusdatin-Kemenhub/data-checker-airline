from collections.abc import Sequence
from typing import Any, cast

import pandas as pd

from checker.scorecard import METRICS, metric_percentage
from store import read

# --- CONSTANTS ---

ALL_AIRLINES = ("", "Semua Maskapai")


# --- HELPERS ---

# Function to fetch one stored summary slice from DB2, because all report endpoints share one snapshot selector
def _latest(
    scopes: Sequence[str] = ("global",),
    month: str | None = None,
    run_id: str | None = None,
    airline: str | None = None,
) -> dict[str, Any] | None:
    return read.summary_report(scopes, month, run_id, airline)


# --- REPORT ENDPOINTS ---

# Function to return headline KPI totals from the global summary
def kpis(month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    run = _latest(month=month, run_id=run_id)
    return run.get("kpis", {}) if run else {}


# Function to return metric percentages and passed/eligible counts
def metrics(month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    run = _latest(month=month, run_id=run_id)
    return run.get("metrics", {}) if run else {}


# Function to return narrative quality insights
def insights(month: str | None = None, run_id: str | None = None) -> list[Any]:
    run = _latest(month=month, run_id=run_id)
    return run.get("insights", []) if run else []


# Function to aggregate daily summaries into weekly or monthly trends, because averaging rates loses weights
def trends(period: str = "day", month: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
    run = _latest(("day",), month=month, run_id=run_id)
    daily: list[dict[str, Any]] = run.get("daily", []) if run else []
    if period not in ("week", "month") or not daily:
        return daily

    # This part sums raw flight/KPI counts across each calendar week or month
    frame = pd.DataFrame(daily)
    frame["tanggal"] = pd.to_datetime(frame["tanggal"])
    frame["period_key"] = frame["tanggal"].dt.to_period("W" if period == "week" else "M").astype(str)
    agg = frame.groupby("period_key").agg(
        total=("total", "sum"), pax=("pax", "sum"), lengkap=("lengkap", "sum"),
        tidak_lengkap=("tidak_lengkap", "sum"), valid=("valid", "sum"),
        tidak_sesuai=("tidak_sesuai", "sum"), warning=("warning", "sum"), duplikat=("duplikat", "sum"),
    )

    # This part accumulates passed and eligible counters before recalculating metric percentages
    buckets: dict[str, dict[str, Any]] = {}
    for row, key in zip(daily, frame["period_key"]):
        bucket = buckets.setdefault(key, {
            "counts": {name: {"passed": 0, "eligible": 0} for name in METRICS},
            "missing": set(),
        })
        per_row: Any = row.get("metric_counts")
        for name in METRICS:
            count_raw: Any = cast(dict[str, Any], per_row).get(name) if isinstance(per_row, dict) else None
            if not isinstance(count_raw, dict):
                bucket["missing"].add(name)
                continue
            count_map = cast(dict[str, Any], count_raw)
            if "passed" not in count_map or "eligible" not in count_map:
                bucket["missing"].add(name)
                continue
            bucket["counts"][name]["passed"] += int(count_map["passed"])
            bucket["counts"][name]["eligible"] += int(count_map["eligible"])

    records: list[dict[str, Any]] = [
        {str(k): v for k, v in row.items()}
        for row in agg.reset_index().rename(columns={"period_key": "tanggal"}).round(1).to_dict("records")
    ]
    for row in records:
        bucket = buckets[row["tanggal"]]
        row["metric_counts"] = {}
        for name in METRICS:
            if name in bucket["missing"]:
                row["metric_counts"][name] = None
                row[name] = None
            else:
                count = bucket["counts"][name]
                row["metric_counts"][name] = count
                row[name] = metric_percentage(count)
    return records


# Function to return daily summaries across all airlines or filtered to one airline
def daily_by_airline(airline: str | None = None, month: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
    single_airline = bool(airline and airline not in ALL_AIRLINES)
    scope = ("day_airline",) if single_airline else ("day",)
    run = _latest(scope, month=month, run_id=run_id, airline=airline if single_airline else None)
    if not run:
        return []
    if not single_airline:
        return run.get("daily", [])
    return [row for row in run.get("daily_by_airline", []) if row.get("airline") == airline]


# Function to forward paginated findings filters to snapshot storage
def findings(
    mark: str | None = None,
    airline: str | None = None,
    q: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    offset: int = 0,
    limit: int = 25,
    month: str | None = None,
    run_id: str | None = None,
    view: str = "summary",
    airline_view: bool = False,
) -> dict[str, Any]:
    return read.findings(
        mark=mark, airline=airline, q=q, from_date=from_date,
        to_date=to_date, offset=offset, limit=limit, month=month, run_id=run_id,
        view=view, airline_view=airline_view,
    )


# Function to return per-airline scorecard rows
def scorecard(month: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
    run = _latest(("airline",), month=month, run_id=run_id)
    return run.get("scorecard", []) if run else []
