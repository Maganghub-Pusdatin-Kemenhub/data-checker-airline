from collections.abc import Hashable
from typing import Any

import pandas as pd

from checker.labels import KEY, finding_mask

# --- CONSTANTS ---

MONTH_NAMES = [
    "", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]

# Fixed display priority: completeness first, then conformity, then reasonableness
PRIORITY = [
    ("MISS_FLT_NUMBER", "Nomor penerbangan kosong"),
    ("MISS_FLT_DATE", "Tanggal penerbangan kosong atau tidak terbaca"),
    ("MISS_ORI", "Kode bandara asal kosong"),
    ("MISS_DEST", "Kode bandara tujuan kosong"),
    ("MISS_DIST", "Jarak penerbangan kosong"),
    ("MISS_PCF", "Bobot penumpang (PCF) kosong"),
    ("MISS_HOUR", "Durasi penerbangan kosong"),
    ("MISS_SEAT", "Jumlah kursi kosong"),
    ("MISS_PAX", "Jumlah penumpang kosong"),
    ("MISS_DETAIL", "Rincian kebangsaan penumpang tidak dikirim"),
    ("MISS_PAXNAT", "Jumlah penumpang per kebangsaan kosong"),
    ("FORMAT_NAT", "Kode kebangsaan tidak sesuai standar ISO2"),
    ("FORMAT_HOUR", "Format durasi penerbangan tidak sesuai HH:MM"),
    ("FORMAT_NUM_DIST", "Jarak penerbangan terisi tetapi bukan angka"),
    ("FORMAT_NUM_PCF", "Bobot penumpang (PCF) terisi tetapi bukan angka"),
    ("FORMAT_NUM_SEAT", "Jumlah kursi terisi tetapi bukan angka"),
    ("FORMAT_NUM_PAX", "Jumlah penumpang terisi tetapi bukan angka"),
    ("FORMAT_NUM_PAXNAT", "Jumlah penumpang per kebangsaan bukan angka"),
    ("WARN_PCF_ZERO", "Bobot rata-rata penumpang 0 kg atau negatif (tidak wajar)"),
    ("WARN_DIST_ZERO", "Jarak penerbangan 0 km (tidak wajar)"),
    ("WARN_PAX_OVER_SEAT", "Jumlah penumpang melebihi kapasitas kursi"),
    ("WARN_SUM_MISMATCH", "Jumlah kebangsaan tidak sama dengan total penumpang"),
    ("WARN_PAXNAT_NEG", "Jumlah penumpang per kebangsaan negatif"),
]

TECH_FIELDS = [
    "FLT_NUMBER", "FLT_DATE", "ORI", "DEST", "AIRCRAFT_HOUR",
    "DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL",
]
DUP_FIELDS = ["PASSENGER", "PASSENGER_SEAT", "PCF", "AIRCRAFT_HOUR", "DISTANCE"]


# --- HELPERS ---

# Function to format a flight date as YYYY-MM-DD, because JSON responses use ISO strings
def _format_iso(value: Any) -> str:
    return value.strftime("%Y-%m-%d") if pd.notna(value) else ""


# Function to stringify technical field values cleanly, because whole floats like 100.0 should render as "100"
def _clean_text(value: Any) -> str:
    if value is None or (pd.api.types.is_scalar(value) and pd.isna(value)):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


# Function to convert ref_id milliseconds into WIB display text, because UI timestamps follow UTC+7
def _format_wib(ref_id: Any) -> str:
    if ref_id is None or not pd.api.types.is_scalar(ref_id):
        return ""
    ms: Any = pd.to_numeric(ref_id, errors="coerce")
    if pd.isna(ms):
        return ""
    try:
        ts = pd.Timestamp(int(ms), unit="ms", tz="UTC") + pd.Timedelta(hours=7)  # fixed UTC+7 offset for WIB
    except (TypeError, ValueError, OverflowError):
        return ""
    return f"{ts.day:02d} {MONTH_NAMES[ts.month]} {ts.year} {ts.hour:02d}:{ts.minute:02d} WIB"


# Function to index nationality details per flight row, because findings cards show raw codes and invalid entries
def _map_nationalities(nationalities: pd.DataFrame | None) -> dict[Hashable, dict[str, Any]]:
    by_row: dict[Hashable, dict[str, Any]] = {}
    if nationalities is None or len(nationalities) == 0:
        return by_row

    totals: dict[Hashable, float] = {}
    for entry in nationalities.itertuples(index=False):
        bucket = by_row.setdefault(entry.idx, {"entries": [], "bad": [], "total": None})
        code = str(entry.raw) if entry.raw is not None else ""
        bucket["entries"].append([code, str(entry.pax_raw) if entry.pax_raw is not None else ""])
        if not bool(entry.spec_ok):
            bucket["bad"].append(code)
        if pd.notna(entry.pax):
            totals[entry.idx] = totals.get(entry.idx, 0.0) + float(entry.pax)

    # This part finalizes total nationality counts per flight after summing entries
    for idx, total in totals.items():         # format summed pax as int when whole, else 2 decimals
        by_row[idx]["total"] = int(total) if total.is_integer() else round(total, 2)
    return by_row


# Function to group duplicate flight records together, because the UI compares all submissions sharing one key
def _map_duplicates(flights: pd.DataFrame, flags: pd.DataFrame) -> dict[Hashable, dict[str, Any]]:
    by_row: dict[Hashable, dict[str, Any]] = {}
    if "DUP" not in flags.columns or not flags["DUP"].any():
        return by_row

    dups = flights[flags["DUP"].to_numpy()]
    for _, group in dups.groupby(KEY, sort=False):
        members = [
            {
                "id": _clean_text(row.get("id")),
                "kirim": _format_wib(row.get("ref_id")),
                **{col: _clean_text(row.get(col)) for col in DUP_FIELDS},
            }
            for _, row in group.sort_values("id").iterrows()
        ]
        for idx in group.index:
            by_row[idx] = {"jumlah": len(members), "anggota": members}
    return by_row


# Function to serialize one flight record for dashboard display, because findings and valid rows share one schema
def _format_row(
    row: Any,
    flag_subset: pd.DataFrame,
    idx: Hashable,
    nat_map: dict[Hashable, dict[str, Any]] | None = None,
    dup_map: dict[Hashable, dict[str, Any]] | None = None,
    include_tech: bool = True,
) -> dict[str, Any]:
    hits = [item for item in PRIORITY if flag_subset.at[idx, item[0]]] if include_tech else []
    problems = [item[1] for item in hits]
    flight_date: Any = row["FLT_DATE"]
    day_label = f"{flight_date.day:02d} {MONTH_NAMES[flight_date.month]}" if pd.notna(flight_date) else "-"
    dup_info = dup_map.get(idx) if (include_tech and dup_map) else None

    if problems:
        detail = "; ".join(problems)
    elif dup_info:
        detail = f"Tercatat ganda untuk kode penerbangan dan tanggal yang sama ({dup_info['jumlah']} kiriman)."
    else:
        detail = "Tidak ada masalah terdeteksi"

    out: dict[str, Any] = {
        "title": f"{row['FLT_NUMBER']} - {day_label}",
        "flt_date": _format_iso(flight_date),
        "detail": detail,
        "airline": row["airlines_id"],
        "route": f"{row['ORI']}-{row['DEST']}",
        "lengkap": bool(flag_subset.at[idx, "LENGKAP"]),
        "isi": flag_subset.at[idx, "ISI"],
        "flags": [item[0] for item in hits],
        "problems": problems,
    }
    if include_tech:                         # attach technical values only when caller needs finding drilldowns
        nat_info = nat_map.get(idx) if nat_map else None
        out["teknis"] = {
            "id": _clean_text(row.get("id")),
            "kirim": _format_wib(row.get("ref_id")),
            "nilai": {
                col: (_format_iso(flight_date) if col == "FLT_DATE" else _clean_text(row.get(col)))
                for col in TECH_FIELDS
            },
            "nat": nat_info["entries"] if nat_info else [],
            "nat_bad": nat_info["bad"] if nat_info else [],
            "nat_total": nat_info["total"] if nat_info else None,
        }
    if dup_info:
        out["dup"] = dup_info
    return out


# --- PUBLIC BUILDERS ---

# Function to build per-row dashboard display payloads and airline finding counts in DataFrame order
def build(
    flights: pd.DataFrame, flags: pd.DataFrame, nationalities: pd.DataFrame | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    is_finding = flags["IS_FINDING"] if "IS_FINDING" in flags.columns else finding_mask(flags)
    nat_map = _map_nationalities(nationalities)
    dup_map = _map_duplicates(flights, flags)
    totals: dict[Any, Any] = flights.loc[is_finding, "airlines_id"].value_counts().to_dict()
    rows = [
        _format_row(row, flags, idx, nat_map, dup_map, include_tech=bool(is_finding.at[idx]))
        for idx, row in flights.iterrows()
    ]
    return rows, {str(k): int(v) for k, v in totals.items()}
