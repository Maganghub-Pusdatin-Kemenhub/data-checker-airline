from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

import pandas as pd
import pycountry

# --- CONSTANTS & TYPES ---

ISO2 = {country.alpha_2 for country in pycountry.countries}
NUM_COLS = ["DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER"]
KEY = ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST"]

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

Progress = Callable[[str, int], None]


@dataclass
class CheckedRows:
    frame: pd.DataFrame
    flags: pd.DataFrame
    nationalities: pd.DataFrame


# --- RULE EVALUATION ---

# Function to evaluate all 23 spec and warning flags per flight, because labels and scores depend on independent flags
def evaluate(flights: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    for col in NUM_COLS:
        if col + "_N" not in flights.columns:
            flights[col + "_N"] = pd.to_numeric(flights[col], errors="coerce")

    flags = pd.DataFrame(index=flights.index)
    hour = flights["AIRCRAFT_HOUR"].astype(str).str.strip()
    hour_present = flights["AIRCRAFT_HOUR"].notna() & (hour != "")

    # Check required scalar fields and numeric format compliance.
    flags["MISS_FLT_NUMBER"] = ~(flights["FLT_NUMBER"].notna() & (flights["FLT_NUMBER"].astype(str).str.strip() != ""))
    flags["MISS_FLT_DATE"] = flights["FLT_DATE"].isna()
    flags["MISS_ORI"] = ~(flights["ORI"].notna() & (flights["ORI"].astype(str).str.strip() != ""))
    flags["MISS_DEST"] = ~(flights["DEST"].notna() & (flights["DEST"].astype(str).str.strip() != ""))
    flags["MISS_HOUR"] = ~hour_present
    for suffix, col in (("DIST", "DISTANCE"), ("PCF", "PCF"), ("SEAT", "PASSENGER_SEAT"), ("PAX", "PASSENGER")):
        present = flights[col].notna() & (flights[col].astype(str).str.strip() != "")
        flags["MISS_" + suffix] = ~present
        flags["FORMAT_NUM_" + suffix] = present & flights[col + "_N"].isna()

    # Unpack nationality breakdowns and roll their checks back up to each flight row.
    detail = flights["PASSENGER_DETAIL"]
    entry_count = pd.Series(
        [len(cast(list[Any], items)) if isinstance(items, list) else 0 for items in detail],
        index=flights.index,
    )
    has_detail = detail.notna() & (entry_count > 0)
    flags["MISS_DETAIL"] = ~has_detail

    nat_rows: list[dict[str, Any]] = []
    for row_idx, raw_detail in detail.items():
        if not isinstance(raw_detail, list):
            continue
        for raw_entry in cast(list[Any], raw_detail):
            entry = cast(dict[str, Any], raw_entry) if isinstance(raw_entry, dict) else {}
            pax_val: Any = entry.get("PAX_NATIONALITY")
            pax_present = pax_val is not None and str(pax_val).strip() not in ("", "nan", "NaN")
            nat_rows.append({
                "idx": row_idx,
                "raw": str(entry.get("NATIONALITY", "")).strip(),
                "pax_present": pax_present,
                "pax_raw": str(pax_val).strip() if pax_present else "",
            })

    nat = pd.DataFrame(nat_rows) if nat_rows else pd.DataFrame(columns=["idx", "raw", "pax_present", "pax_raw"])
    nat["pax"] = pd.to_numeric(nat["pax_raw"], errors="coerce")
    nat["spec_ok"] = nat["raw"].str.upper().isin(ISO2)
    nat["pax_notnum"] = nat["pax_present"] & nat["pax"].isna()
    nat["pax_negatif"] = nat["pax"].notna() & (nat["pax"] < 0)
    if len(nat):
        nat_agg = nat.groupby("idx", sort=False).agg(
            iso_all=("spec_ok", "all"),
            pax_all=("pax_present", "all"),
            pax_notnum=("pax_notnum", "any"),
            pax_neg=("pax_negatif", "any"),
            detail_sum=("pax", "sum"),
        ).reindex(flights.index)
        iso_all = nat_agg["iso_all"].eq(True)
        pax_all = nat_agg["pax_all"].eq(True)
        pax_notnum = nat_agg["pax_notnum"].eq(True)
        pax_neg = nat_agg["pax_neg"].eq(True)
        detail_sum = nat_agg["detail_sum"]
    else:
        no_hit = pd.Series(False, index=flights.index)
        iso_all = pax_all = pax_notnum = pax_neg = no_hit
        detail_sum = pd.Series(float("nan"), index=flights.index, dtype=float)

    # Assign conformity format flags and internal reasonableness warnings.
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
    flags["WARN_SUM_MISMATCH"] = has_detail & (detail_sum.fillna(-1) != flights["PASSENGER_N"])
    return flags, nat


# --- CLASSIFICATION & ROW BUILDER ---

# Function to assign LENGKAP and ISI labels per row, because completeness and content are separate dimensions
def classify(flags: pd.DataFrame) -> pd.DataFrame:
    out = flags.copy()
    out["LENGKAP"] = ~out[MISS_FLAGS].any(axis=1)
    non_conforming = out[FORMAT_FLAGS].any(axis=1)
    unreasonable = out[WARN_FLAGS].any(axis=1)

    out["ISI"] = "Tidak Dinilai"
    out.loc[unreasonable, "ISI"] = "Warning"
    out.loc[non_conforming, "ISI"] = "Tidak Sesuai"
    out.loc[out["LENGKAP"] & ~unreasonable & ~non_conforming, "ISI"] = "Valid"
    return out


# Function to mark duplicate flight keys, because duplicates are tracked separately from LENGKAP and ISI
def duplicate_mask(flights: pd.DataFrame) -> pd.Series:
    return flights.groupby(KEY)["id"].transform("size") > 1


# Function to run all row-level checks on normalized flights, because reports need aligned flags and nationalities
def build(flights: pd.DataFrame, progress: Progress | None = None) -> CheckedRows:
    if not flights.index.is_unique:
        raise ValueError("Indeks tabel pemeriksaan harus unik agar rincian tetap sejajar.")

    flights = flights.copy(deep=True)
    if "airlines_id" in flights.columns:
        raw_airlines = flights["airlines_id"]
        if any(isinstance(code, str) and code.endswith(" ") for code in raw_airlines):
            cleaned = [code.rstrip(" ") if isinstance(code, str) else code for code in raw_airlines]
            flights["airlines_id"] = pd.Series(cleaned, index=flights.index)

    if progress:
        progress("Memeriksa aturan spesifikasi", 15)
    flags, nationalities = evaluate(flights)
    if progress:
        progress("Pelabelan record", 45)
    flags = classify(flags)
    flags["DUP"] = duplicate_mask(flights)
    flags["IS_FINDING"] = (~flags["LENGKAP"]) | flags["ISI"].ne("Valid") | flags["DUP"]
    return CheckedRows(flights, flags, nationalities)
