from typing import Any, cast

import pandas as pd

from checker.nationalities import ISO2, map_nationality
from etl_trace import span

# --- FLAG FAMILIES ---

NUM_COLS = ["DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]

# Completeness (MISS_*), written-rule conformity (FORMAT_*), and internal sanity checks (WARN_*)
MISS_FLAGS = [
    "MISS_FLT_NUMBER", "MISS_FLT_DATE", "MISS_ORI", "MISS_DEST",
    "MISS_DIST", "MISS_PCF", "MISS_HOUR", "MISS_SEAT", "MISS_PAX",
    "MISS_DETAIL", "MISS_PAXNAT",
]
FORMAT_FLAGS = [
    "FORMAT_NAT", "FORMAT_HOUR", "FORMAT_NUM_DIST", "FORMAT_NUM_PCF",
    "FORMAT_NUM_SEAT", "FORMAT_NUM_PAX", "FORMAT_NUM_PAXNAT",
]
WARN_FLAGS = [
    "WARN_PCF_ZERO", "WARN_DIST_ZERO", "WARN_PAX_OVER_SEAT",
    "WARN_SUM_MISMATCH", "WARN_PAXNAT_NEG",
]


# --- HELPERS ---

# Function to test whether a column has non-blank text, because non-numeric strings still count as present
def _has_value(flights: pd.DataFrame, col: str) -> pd.Series:
    return flights[col].notna() & (flights[col].astype(str).str.strip() != "")


# Function to flatten nationality detail arrays into one row per entry, because rules evaluate each nationality line
def _collect_nationalities(flights: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for row_idx, detail in flights["PASSENGER_DETAIL"].items():
        if not isinstance(detail, list):      # skip missing or malformed detail values
            continue
        for raw_entry in cast(list[Any], detail):
            entry = cast(dict[str, Any], raw_entry) if isinstance(raw_entry, dict) else {}
            pax_val: Any = entry.get("PAX_NATIONALITY")
            pax_present = pax_val is not None and str(pax_val).strip() not in ("", "nan", "NaN")
            rows.append({
                "idx": row_idx,
                "raw": str(entry.get("NATIONALITY", "")).strip(),
                "pax": pd.to_numeric(pax_val, errors="coerce"),
                "pax_present": pax_present,
                "pax_raw": str(pax_val).strip() if pax_present else "",
            })

    nat = pd.DataFrame(rows)
    if nat.empty:                             # supply expected columns when no row has nationality entries
        nat = pd.DataFrame(columns=["idx", "raw", "pax", "pax_present", "pax_raw"])
    nat["spec_ok"] = nat["raw"].str.upper().isin(ISO2)
    nat["mapped"] = nat["raw"].map(map_nationality)
    nat["pax_notnum"] = nat["pax_present"] & nat["pax"].isna()
    nat["pax_negatif"] = nat["pax"].notna() & (nat["pax"] < 0)
    return nat


# --- RULE EVALUATION ---

# Function to evaluate all 23 spec and warning flags per flight, because labels and scores depend on independent flags
def evaluate(flights: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    with span("checker.spec_rules.evaluate"):
        for col in NUM_COLS:                  # ensure numeric *_N helper columns exist for direct comparisons
            if col + "_N" not in flights.columns:
                flights[col + "_N"] = pd.to_numeric(flights[col], errors="coerce")

        flags = pd.DataFrame(index=flights.index)
        hour = flights["AIRCRAFT_HOUR"].astype(str).str.strip()
        hour_present = flights["AIRCRAFT_HOUR"].notna() & (hour != "")

        # This part checks required scalar fields and numeric format compliance
        flags["MISS_FLT_NUMBER"] = ~_has_value(flights, "FLT_NUMBER")
        flags["MISS_FLT_DATE"] = flights["FLT_DATE"].isna()
        flags["MISS_ORI"] = ~_has_value(flights, "ORI")
        flags["MISS_DEST"] = ~_has_value(flights, "DEST")
        flags["MISS_HOUR"] = ~hour_present
        for suffix, col in (("DIST", "DISTANCE"), ("PCF", "PCF"), ("SEAT", "PASSENGER_SEAT"), ("PAX", "PASSENGER")):
            flags["MISS_" + suffix] = ~_has_value(flights, col)
            flags["FORMAT_NUM_" + suffix] = _has_value(flights, col) & flights[col + "_N"].isna()

        # This part unpacks nationality breakdowns and rolls their checks back up to each flight row
        detail = flights["PASSENGER_DETAIL"]
        entry_count = pd.Series(
            [len(cast(list[Any], items)) if isinstance(items, list) else 0 for items in detail],
            index=flights.index,
        )
        has_detail = detail.notna() & (entry_count > 0)
        flags["MISS_DETAIL"] = ~has_detail

        nat = _collect_nationalities(flights)
        nat_idx = nat["idx"] if len(nat) else pd.Series(dtype=flights.index.dtype)
        iso_all = nat["spec_ok"].groupby(nat_idx).all().reindex(flights.index).eq(True)
        pax_all = nat["pax_present"].groupby(nat_idx).all().reindex(flights.index).eq(True)
        pax_notnum = nat["pax_notnum"].groupby(nat_idx).any().reindex(flights.index).eq(True)
        pax_neg = nat["pax_negatif"].groupby(nat_idx).any().reindex(flights.index).eq(True)

        # This part assigns conformity format flags and internal reasonableness warnings
        flags["FORMAT_NAT"] = has_detail & ~iso_all
        flags["FORMAT_HOUR"] = hour_present & ~hour.str.match(r"^\d{2}:\d{2}$")
        flags["FORMAT_NUM_PAXNAT"] = has_detail & pax_notnum
        flags["MISS_PAXNAT"] = has_detail & ~pax_all

        flags["WARN_PCF_ZERO"] = flights["PCF_N"].notna() & (flights["PCF_N"] <= 0)
        flags["WARN_DIST_ZERO"] = flights["DISTANCE_N"] == 0
        flags["WARN_PAX_OVER_SEAT"] = (
            flights["PASSENGER_N"].notna()
            & flights["PASSENGER_SEAT_N"].notna()
            & (flights["PASSENGER_N"] > flights["PASSENGER_SEAT_N"])
        )
        flags["WARN_PAXNAT_NEG"] = has_detail & pax_neg

        detail_sum = (
            nat["pax"].groupby(nat_idx).sum().reindex(flights.index)
            if len(nat)
            else pd.Series(index=flights.index, dtype=float)
        )
        flags["WARN_SUM_MISMATCH"] = has_detail & (detail_sum.fillna(-1) != flights["PASSENGER_N"])  # -1 forces mismatch if NaN
        return flags, nat
