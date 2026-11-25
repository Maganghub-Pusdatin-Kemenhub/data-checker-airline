from typing import Any, cast

import pandas as pd

from checker import findings as findings_mod
from checker import insights as insights_mod
from checker import scorecard as scorecard_mod
from checker.rows import CheckedRows, Progress
from etl_trace import span


# --- HELPERS ---

# Function to replace pandas NaN with None for JSON output, because dicts and lists stay untouched
def _clean_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return cast(Any, value)
    return None if pd.isna(value) else value


# Function to derive a deterministic source timestamp from ref_id, because file mtimes change across rebuilds
def _source_stamp(flights: pd.DataFrame) -> str:
    if "ref_id" not in flights.columns:
        return ""
    ref_ms = pd.to_numeric(flights["ref_id"], errors="coerce")
    if not ref_ms.notna().any():
        return ""
    ts = pd.to_datetime(int(ref_ms.max()), unit="ms", utc=True)  # ref_id is Unix milliseconds
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


# Function to serve as a no-op progress callback, because callers may omit progress updates
def _ignore_progress(_phase: str, _pct: int) -> None:
    return None


# --- REPORT ASSEMBLY ---

# Function to assemble the full dashboard report dictionary, because DB publication writes all views atomically
def build(checked: CheckedRows, progress: Progress | None = None) -> dict[str, Any]:
    with span("checker.reports.build"):
        flights, flags, nationalities = checked.frame, checked.flags, checked.nationalities
        notify: Progress = progress if progress is not None else _ignore_progress

        # This part builds aggregated scorecards and time series first, because findings reuse no metric totals
        notify("Menghitung skor dan tren", 55)
        scorecard = scorecard_mod.build(flights, flags, nationalities)
        metrics = scorecard_mod.global_metrics(flights, flags)
        daily = scorecard_mod.daily(flights, flags)
        daily_by_airline = scorecard_mod.daily_by_airline(flights, flags)

        # This part builds row-level findings and valid rows sorted identically for pagination
        notify("Menyusun temuan", 70)
        finding_rows, findings_by_airline = findings_mod.build(flights, flags, nationalities)
        valid_rows = findings_mod.build_valid(flights, flags, nationalities)

        notify("Menyusun insight", 85)
        insights = insights_mod.build(flights, flags, metrics, scorecard)

        # This part computes global KPI counts excluding duplicates from completeness/content breakdowns
        base = ~flags["DUP"]
        kpis = {
            "total": len(flights),
            "base": int(base.sum()),
            "lengkap": int((flags["LENGKAP"] & base).sum()),
            "tidak_lengkap": int((~flags["LENGKAP"] & base).sum()),
            "valid": int(((flags["ISI"] == "Valid") & base).sum()),
            "tidak_sesuai": int(((flags["ISI"] == "Tidak Sesuai") & base).sum()),
            "warning": int(((flags["ISI"] == "Warning") & base).sum()),
            "duplikat": int(flags["DUP"].sum()),
            "pax": int(flights["PASSENGER_N"].sum()),
            "periode": f"{flights['FLT_DATE'].min():%Y-%m}",
            "total_findings": int(((~flags["LENGKAP"]) | (flags["ISI"] != "Valid") | flags["DUP"]).sum()),
        }
        scorecard_rows: list[dict[str, Any]] = [
            {str(k): _clean_value(v) for k, v in row.items()} for row in scorecard.to_dict("records")
        ]

        return {
            "sumber_stempel": _source_stamp(flights),
            "kpis": kpis,
            "metrics": metrics,
            "daily": daily,
            "daily_by_airline": daily_by_airline,
            "scorecard": scorecard_rows,
            "findings": finding_rows,
            "findings_total_by_airline": findings_by_airline,
            "valid_rows": valid_rows,
            "insights": insights,
        }
