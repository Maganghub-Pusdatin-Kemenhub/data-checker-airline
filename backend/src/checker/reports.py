from typing import Any

import pandas as pd

from checker import findings as findings_mod
from checker import scorecard as scorecard_mod
from checker.rows import CheckedRows, Progress


# --- HELPERS ---

# Function to derive a deterministic source timestamp from ref_id, because file mtimes change across rebuilds
def _source_stamp(flights: pd.DataFrame) -> str:
    if "ref_id" not in flights.columns:
        return ""
    ref_ms = pd.to_numeric(flights["ref_id"], errors="coerce")
    if not ref_ms.notna().any():
        return ""
    ts = pd.to_datetime(int(ref_ms.max()), unit="ms", utc=True)  # ref_id is Unix milliseconds
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


# --- REPORT ASSEMBLY ---

# Function to assemble the full dashboard report dictionary, because DB publication writes all views atomically
def build(checked: CheckedRows, progress: Progress | None = None) -> dict[str, Any]:
    flights, flags, nationalities = checked.frame, checked.flags, checked.nationalities

    # This part builds aggregated scorecards and time series first, because findings reuse no metric totals
    if progress:
        progress("Menghitung skor dan tren", 55)
    scorecard = scorecard_mod.build(flights, flags, nationalities)
    metrics = scorecard_mod.global_metrics(flights, flags)
    daily = scorecard_mod.daily(flights, flags)
    daily_by_airline = scorecard_mod.daily_by_airline(flights, flags)

    # This part builds per-row display payloads aligned with DataFrame order for DB publication
    if progress:
        progress("Menyusun temuan", 70)
    display_rows, findings_by_airline = findings_mod.build(flights, flags, nationalities)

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
        "total_findings": int(flags["IS_FINDING"].sum()),
    }

    return {
        "sumber_stempel": _source_stamp(flights),
        "kpis": kpis,
        "metrics": metrics,
        "daily": daily,
        "daily_by_airline": daily_by_airline,
        "scorecard": scorecard,
        "display_rows": display_rows,
        "findings_total_by_airline": findings_by_airline,
    }
