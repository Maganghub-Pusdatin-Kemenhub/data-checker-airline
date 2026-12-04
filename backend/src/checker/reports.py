from collections.abc import Hashable, Mapping, Sequence
from datetime import date, datetime
import hashlib
import json
import math
from typing import Any, cast

import pandas as pd

from checker.rules import CheckedRows, KEY, Progress, WARN_FLAGS

# --- CONSTANTS ---

MONTH_NAMES = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]

PRIORITY = [
    ("MISS_FLT_NUMBER", "Nomor penerbangan kosong"), ("MISS_FLT_DATE", "Tanggal penerbangan kosong atau tidak terbaca"),
    ("MISS_ORI", "Kode bandara asal kosong"), ("MISS_DEST", "Kode bandara tujuan kosong"),
    ("MISS_DIST", "Jarak penerbangan kosong"), ("MISS_PCF", "Bobot penumpang (PCF) kosong"),
    ("MISS_HOUR", "Durasi penerbangan kosong"), ("MISS_SEAT", "Jumlah kursi kosong"),
    ("MISS_PAX", "Jumlah penumpang kosong"), ("MISS_DETAIL", "Rincian kebangsaan penumpang tidak dikirim"),
    ("MISS_PAXNAT", "Jumlah penumpang per kebangsaan kosong"), ("FORMAT_NAT", "Kode kebangsaan tidak sesuai standar ISO2"),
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

FLAG_COLS = [item[0] for item in PRIORITY]
METRICS = ["kelengkapan", "kesesuaian", "kewajaran", "keunikan"]
GRID_INT = ["total", "pax", "lengkap", "tidak_lengkap", "valid", "tidak_sesuai", "warning", "duplikat"]
TECH_FIELDS = ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST", "AIRCRAFT_HOUR", "DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]
DUP_FIELDS = ["PASSENGER", "PASSENGER_SEAT", "PCF", "AIRCRAFT_HOUR", "DISTANCE"]
EMPTY_COUNTS = {metric: {"passed": 0, "eligible": 0} for metric in METRICS}


# --- TEXT & METRIC HELPERS ---

# Function to stringify technical field values cleanly, because whole floats like 100.0 render as "100"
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
        ts = pd.Timestamp(int(ms), unit="ms", tz="UTC") + pd.Timedelta(hours=7)
    except (TypeError, ValueError, OverflowError):
        return ""
    return f"{ts.day:02d} {MONTH_NAMES[ts.month]} {ts.year} {ts.hour:02d}:{ts.minute:02d} WIB"


# Function to divide integers with half-to-even rounding, because floats drift on exact .x5 ties
def _round_ratio(numerator: int, denominator: int) -> int:
    quotient, remainder = divmod(numerator, denominator)
    if remainder * 2 > denominator or (remainder * 2 == denominator and quotient % 2):
        quotient += 1
    return quotient


# Function to convert passed/eligible counts to a 1-decimal percentage, because 0 eligible means unavailable
def metric_percentage(counts: dict[str, int]) -> float | None:
    if not counts["eligible"]:
        return None
    return _round_ratio(counts["passed"] * 1000, counts["eligible"]) / 10


# Function to compute (passed, eligible) boolean masks per metric, because rules stay independent
def _metric_masks(flags: pd.DataFrame) -> dict[str, tuple[pd.Series, pd.Series]]:
    base = ~flags["DUP"]
    has_num = ~flags["MISS_DIST"] | ~flags["MISS_PCF"] | ~flags["MISS_SEAT"] | ~flags["MISS_PAX"]
    run_conformity = ~flags["MISS_HOUR"] | ~flags["MISS_DETAIL"] | has_num
    run_reasonableness = (~flags["MISS_PCF"]) | (~flags["MISS_DIST"]) | (~flags["MISS_SEAT"] & ~flags["MISS_PAX"]) | (~flags["MISS_DETAIL"])
    non_conforming = flags["ISI"] == "Tidak Sesuai"
    has_warning = flags[WARN_FLAGS].any(axis=1)
    return {
        "kelengkapan": (flags["LENGKAP"] & base, base),
        "kesesuaian": ((~non_conforming) & base & run_conformity, base & run_conformity),
        "kewajaran": (~has_warning & base & run_reasonableness, base & run_reasonableness),
        "keunikan": (~flags["DUP"], pd.Series(True, index=flags.index)),
    }


# Function to sum passed and eligible counts per group key, because airlines and days roll up from exact counts
def _grouped_counts(flags: pd.DataFrame, groupers: list[Any]) -> dict[tuple[Any, ...], dict[str, dict[str, int]]]:
    masks = _metric_masks(flags)
    key_cols = [f"_group_{i}" for i in range(len(groupers))]
    work = pd.DataFrame({name: series.to_numpy() for name, series in zip(key_cols, groupers)})
    for metric, (passed, eligible) in masks.items():
        work[f"{metric}__p"] = passed.to_numpy(dtype=bool).astype(int)
        work[f"{metric}__e"] = eligible.to_numpy(dtype=bool).astype(int)

    grouped = work.groupby(key_cols, sort=False, dropna=False).sum()
    result: dict[tuple[Any, ...], dict[str, dict[str, int]]] = {}
    for index, row in grouped.iterrows():
        key = cast(tuple[Any, ...], index) if isinstance(index, tuple) else (index,)
        result[key] = {
            metric: {"passed": int(row[f"{metric}__p"]), "eligible": int(row[f"{metric}__e"])}
            for metric in masks
        }
    return result


# Function to build base grouped count columns, because scorecard, daily, and daily_by_airline share one layout
def _summary_columns(
    flights: pd.DataFrame, flags: pd.DataFrame, grouper: Any, total_col: str, dup_col: str,
) -> dict[str, Any]:
    base = ~flags["DUP"]
    return {
        total_col: flags.groupby(grouper).size(),
        "pax": flights.groupby(grouper)["PASSENGER_N"].sum(),
        "lengkap": (flags["LENGKAP"] & base).groupby(grouper).sum().astype(int),
        "tidak_lengkap": (~flags["LENGKAP"] & base).groupby(grouper).sum().astype(int),
        "valid": ((flags["ISI"] == "Valid") & base).groupby(grouper).sum().astype(int),
        "tidak_sesuai": ((flags["ISI"] == "Tidak Sesuai") & base).groupby(grouper).sum().astype(int),
        "warning": ((flags["ISI"] == "Warning") & base).groupby(grouper).sum().astype(int),
        dup_col: flags["DUP"].groupby(grouper).sum().astype(int),
    }


def _metric_values(counts: dict[str, dict[str, int]]) -> dict[str, float | None]:
    values: dict[str, float | None] = {name: metric_percentage(counts[name]) for name in METRICS}
    available = [val for val in values.values() if val is not None]
    values["skor"] = _round_ratio(sum(round(val * 10) for val in available), len(available)) / 10 if available else None
    return values


# Function to attach metric percentages, optional composite skor, and clean NaN scalars for JSON output
def _finalize_table(
    table: pd.DataFrame, counts_series: list[dict[str, dict[str, int]]], *, include_skor: bool = False,
) -> list[dict[str, Any]]:
    computed = [_metric_values(counts) for counts in counts_series]
    for metric in METRICS:
        table[metric] = [values[metric] for values in computed]
    if include_skor:
        table["skor"] = [values["skor"] for values in computed]
    table["metric_counts"] = counts_series
    records = cast(Sequence[Mapping[Hashable, Any]], table.round(1).to_dict("records"))
    return [
        {str(k): (None if pd.api.types.is_scalar(v) and pd.isna(v) else v) for k, v in row.items()}
        for row in records
    ]


# --- SCORECARD & DAILY BUILDERS ---

# Function to build per-airline scorecard records, because admin views compare airline scores and flag totals
def build_scorecard(
    flights: pd.DataFrame, flags: pd.DataFrame, nationalities: pd.DataFrame | None = None,
) -> list[dict[str, Any]]:
    airlines = flights["airlines_id"]
    scorecard = pd.DataFrame(_summary_columns(flights, flags, airlines, "flights", "dup_rows"))
    counts_by_airline = _grouped_counts(flags, [airlines])

    scorecard.index.name = "airline"
    out = scorecard.reset_index().sort_values(["pax", "airline"], ascending=[False, True], kind="mergesort")
    airline_list = list(out["airline"])
    computed = [_metric_values(counts_by_airline.get((a,), EMPTY_COUNTS)) for a in airline_list]
    for metric in METRICS:
        out[metric] = [values[metric] for values in computed]
    out["skor"] = [values["skor"] for values in computed]
    out["metric_counts"] = [counts_by_airline.get((a,), EMPTY_COUNTS) for a in airline_list]
    aligned = pd.Index(airline_list, name="airline")
    flag_counts = flags[FLAG_COLS].groupby(airlines).sum().astype(int).reindex(aligned)
    out["flag_counts"] = [{col: int(flag_counts.at[a, col]) for col in FLAG_COLS} for a in airline_list]

    # Rank top 5 invalid ISO2 nationality codes per airline.
    top_map: dict[Any, list[dict[str, Any]]] = {}
    total_map: dict[Any, int] = {}
    if nationalities is not None and len(nationalities) > 0:
        bad = nationalities[~nationalities["spec_ok"]].copy()
        if not bad.empty:
            bad["airline"] = bad["idx"].map(flights["airlines_id"])
            for airline, sub in bad.groupby("airline"):
                counts = sub["raw"].str.upper().replace("", "(kosong)").value_counts()
                ordered = sorted((-int(cnt), str(code)) for code, cnt in counts.items())[:5]
                top_map[airline] = [{"code": code, "entries": -neg_cnt} for neg_cnt, code in ordered]
                total_map[airline] = len(sub)

    out["nationality_top"] = [top_map.get(a, []) for a in airline_list]
    out["nationality_bad_total"] = [total_map.get(a, 0) for a in airline_list]
    records = cast(Sequence[Mapping[Hashable, Any]], out.round(1).to_dict("records"))
    return [
        {str(k): (None if pd.api.types.is_scalar(v) and pd.isna(v) else v) for k, v in row.items()}
        for row in records
    ]


# Function to compute global metrics and counts across all rows, because overview KPIs aggregate at report level
def global_metrics(flights: pd.DataFrame, flags: pd.DataFrame) -> dict[str, Any]:
    metric_counts = {
        name: {"passed": int(passed.sum()), "eligible": int(eligible.sum())}
        for name, (passed, eligible) in _metric_masks(flags).items()
    }
    return {**_metric_values(metric_counts), "metric_counts": metric_counts}


# Function to aggregate metrics and flight counts per day, because trend charts plot daily totals
def daily(flights: pd.DataFrame, flags: pd.DataFrame) -> list[dict[str, Any]]:
    day = flights["FLT_DATE"].dt.date
    grouped_counts = _grouped_counts(flags, [day])
    out = pd.DataFrame(_summary_columns(flights, flags, day, "total", "duplikat"))
    out = out.reset_index().rename(columns={"FLT_DATE": "tanggal"})
    out["tanggal"] = out["tanggal"].astype(str)
    counts_by_day = {str(key[0]): val for key, val in grouped_counts.items()}
    return _finalize_table(out, [counts_by_day.get(t, EMPTY_COUNTS) for t in out["tanggal"]])


# Function to aggregate metrics and flags on a complete airline x day grid, because airline filters slice by date
def daily_by_airline(flights: pd.DataFrame, flags: pd.DataFrame) -> list[dict[str, Any]]:
    day = flights["FLT_DATE"].dt.date
    airlines_col = flights["airlines_id"]
    grouped_counts = _grouped_counts(flags, [airlines_col, day])

    grid = pd.MultiIndex.from_product([
        pd.Index(sorted(airlines_col.dropna().unique()), name="airlines_id"),
        pd.Index(sorted(day.dropna().unique()), name="tanggal"),
    ])
    columns = _summary_columns(flights, flags, [airlines_col, day], "total", "duplikat")
    flag_sums = flags[FLAG_COLS].groupby([airlines_col, day]).sum()
    flag_cols_lower = ["flag_" + flag.lower() for flag in FLAG_COLS]
    for flag, col in zip(FLAG_COLS, flag_cols_lower):
        columns[col] = flag_sums[flag]
    out = pd.DataFrame(columns).reindex(grid)
    out[GRID_INT + flag_cols_lower] = out[GRID_INT + flag_cols_lower].fillna(0).astype(int)

    out = out.reset_index().rename(columns={"airlines_id": "airline"})
    out["tanggal"] = out["tanggal"].astype(str)
    out = out[["airline", "tanggal"] + GRID_INT + flag_cols_lower]
    table = _finalize_table(
        out,
        [grouped_counts.get((a, pd.Timestamp(t).date()), EMPTY_COUNTS) for a, t in zip(out["airline"], out["tanggal"])],
    )
    order = ["airline", "tanggal"] + GRID_INT + METRICS + ["metric_counts"] + flag_cols_lower
    return [{col: row[col] for col in order} for row in table]


# --- FINDINGS & REPORT ASSEMBLY ---

# Function to build per-row dashboard display payloads and airline finding counts in DataFrame order
def build_findings(
    flights: pd.DataFrame, flags: pd.DataFrame, nationalities: pd.DataFrame | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    is_finding = flags["IS_FINDING"] if "IS_FINDING" in flags.columns else (
        (~flags["LENGKAP"]) | flags["ISI"].ne("Valid") | flags["DUP"]
    )
    nat_map: dict[Hashable, dict[str, Any]] = {}
    if nationalities is not None and len(nationalities) > 0:
        totals: dict[Hashable, float] = {}
        for entry in nationalities.itertuples(index=False):
            bucket = nat_map.setdefault(entry.idx, {"entries": [], "bad": [], "total": None})
            code = str(entry.raw) if entry.raw is not None else ""
            bucket["entries"].append([code, str(entry.pax_raw) if entry.pax_raw is not None else ""])
            if not bool(entry.spec_ok):
                bucket["bad"].append(code)
            if pd.notna(entry.pax):
                totals[entry.idx] = totals.get(entry.idx, 0.0) + float(entry.pax)
        for idx, total in totals.items():
            nat_map[idx]["total"] = int(total) if total.is_integer() else round(total, 2)

    dup_map: dict[Hashable, dict[str, Any]] = {}
    if "DUP" in flags.columns and flags["DUP"].any():
        for _, group in flights[flags["DUP"].to_numpy()].groupby(KEY, sort=False):
            members = [
                {"id": _clean_text(r.get("id")), "kirim": _format_wib(r.get("ref_id")),
                 **{col: _clean_text(r.get(col)) for col in DUP_FIELDS}}
                for _, r in group.sort_values("id").iterrows()
            ]
            for idx in group.index:
                dup_map[idx] = {"jumlah": len(members), "anggota": members}

    rows: list[dict[str, Any]] = []
    for idx, row in flights.iterrows():
        include_tech = bool(is_finding.at[idx])
        hits = [item for item in PRIORITY if flags.at[idx, item[0]]] if include_tech else []
        problems = [item[1] for item in hits]
        flight_date: Any = row["FLT_DATE"]
        iso_date = flight_date.strftime("%Y-%m-%d") if pd.notna(flight_date) else ""
        day_label = f"{flight_date.day:02d} {MONTH_NAMES[flight_date.month]}" if pd.notna(flight_date) else "-"
        dup_info = dup_map.get(idx) if include_tech else None
        detail = "; ".join(problems) if problems else (
            f"Tercatat ganda untuk kode penerbangan dan tanggal yang sama ({dup_info['jumlah']} kiriman)."
            if dup_info else "Tidak ada masalah terdeteksi"
        )
        out: dict[str, Any] = {
            "title": f"{row['FLT_NUMBER']} - {day_label}", "flt_date": iso_date, "detail": detail,
            "airline": row["airlines_id"], "route": f"{row['ORI']}-{row['DEST']}",
            "lengkap": bool(flags.at[idx, "LENGKAP"]), "isi": flags.at[idx, "ISI"],
            "flags": [item[0] for item in hits], "problems": problems,
        }
        if include_tech:
            nat_info = nat_map.get(idx)
            out["teknis"] = {
                "id": _clean_text(row.get("id")), "kirim": _format_wib(row.get("ref_id")),
                "nilai": {col: (iso_date if col == "FLT_DATE" else _clean_text(row.get(col))) for col in TECH_FIELDS},
                "nat": nat_info["entries"] if nat_info else [],
                "nat_bad": nat_info["bad"] if nat_info else [],
                "nat_total": nat_info["total"] if nat_info else None,
            }
        if dup_info:
            out["dup"] = dup_info
        rows.append(out)

    totals_by_airline: dict[Any, Any] = flights.loc[is_finding, "airlines_id"].value_counts().to_dict()
    return rows, {str(k): int(v) for k, v in totals_by_airline.items()}


# Function to assemble the full dashboard report dictionary, because DB publication writes all views atomically
def build(checked: CheckedRows, progress: Progress | None = None) -> dict[str, Any]:
    flights, flags, nationalities = checked.frame, checked.flags, checked.nationalities

    if progress:
        progress("Menghitung skor dan tren", 55)
    scorecard = build_scorecard(flights, flags, nationalities)
    metrics = global_metrics(flights, flags)
    daily_rows = daily(flights, flags)
    daily_airline_rows = daily_by_airline(flights, flags)

    if progress:
        progress("Menyusun temuan", 70)
    display_rows, findings_by_airline = build_findings(flights, flags, nationalities)

    # Derive deterministic source stamp from ref_id Unix milliseconds.
    source_stamp = ""
    if "ref_id" in flights.columns:
        ref_ms = pd.to_numeric(flights["ref_id"], errors="coerce")
        if ref_ms.notna().any():
            ts = pd.to_datetime(int(ref_ms.max()), unit="ms", utc=True)
            source_stamp = ts.strftime("%Y-%m-%dT%H:%M:%SZ")

    base = ~flags["DUP"]
    kpis = {
        "total": len(flights), "base": int(base.sum()),
        "lengkap": int((flags["LENGKAP"] & base).sum()), "tidak_lengkap": int((~flags["LENGKAP"] & base).sum()),
        "valid": int(((flags["ISI"] == "Valid") & base).sum()), "tidak_sesuai": int(((flags["ISI"] == "Tidak Sesuai") & base).sum()),
        "warning": int(((flags["ISI"] == "Warning") & base).sum()), "duplikat": int(flags["DUP"].sum()),
        "pax": int(flights["PASSENGER_N"].sum()), "periode": f"{flights['FLT_DATE'].min():%Y-%m}",
        "total_findings": int(flags["IS_FINDING"].sum()),
    }

    return {
        "sumber_stempel": source_stamp, "kpis": kpis, "metrics": metrics,
        "daily": daily_rows, "daily_by_airline": daily_airline_rows,
        "scorecard": scorecard, "display_rows": display_rows,
        "findings_total_by_airline": findings_by_airline,
    }


# --- DB PAYLOAD SERIALIZATION ---

# Function to iteratively sanitize pandas/numpy values into strict JSON primitives, because MySQL JSON rejects NaN/NA
def clean(value: Any) -> Any:
    root: list[Any] = [None]
    stack: list[tuple[Any, Any, Any]] = [(root, 0, value)]
    while stack:
        target, key, item = stack.pop()
        while hasattr(item, "item") and not isinstance(item, (dict, list, tuple)):
            item = item.item()
        if isinstance(item, dict):
            out: dict[str, Any] = {}
            target[key] = out
            for k, v in reversed(list(cast(dict[Any, Any], item).items())):
                stack.append((out, str(k), v))
        elif isinstance(item, (list, tuple)):
            seq = list(cast(list[Any] | tuple[Any, ...], item))
            out_list: list[Any] = [None] * len(seq)
            target[key] = out_list
            for idx, v in enumerate(seq):
                stack.append((out_list, idx, v))
        elif item is None or item is pd.NA or item is pd.NaT or (isinstance(item, float) and not math.isfinite(item)):
            target[key] = None
        else:
            target[key] = item.isoformat() if isinstance(item, (datetime, date)) else item
    return root[0]


# Function to dump compact strict JSON with finite numbers only, because MySQL JSON rejects NaN and Inf
def as_json(value: Any) -> str:
    return json.dumps(clean(value), ensure_ascii=False, allow_nan=False, separators=(",", ":"))


# Function to align checked rows and summaries into DB2 SQL tuples, because store/write.py must not import pandas
def build_payloads(
    checked: CheckedRows, report: dict[str, Any], run_id: str,
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    frame, flags = checked.frame, checked.flags
    if not frame.index.equals(flags.index) or not frame.index.is_unique:
        raise ValueError("Indeks rekaman dan flag tidak sejajar.")
    is_finding = flags["IS_FINDING"]
    if report["kpis"]["total"] != len(frame) or report["kpis"]["total_findings"] != int(is_finding.sum()):
        raise ValueError("Jumlah ringkasan tidak cocok dengan rekaman.")

    display: list[Any] = report["display_rows"]
    if len(display) != len(frame):
        raise ValueError("Jumlah rincian laporan tidak cocok dengan rekaman.")

    flights: list[tuple[Any, ...]] = []
    finding_values = is_finding.to_numpy(copy=False)
    duplicate_groups: dict[str, str] = {}
    for pos, (_idx, row) in enumerate(frame.iterrows()):
        f = flags.iloc[pos]
        duplicate = bool(f["DUP"])
        if duplicate:
            dup_key = [row[k].date() if k == "FLT_DATE" and pd.notna(row[k]) else row[k] for k in KEY]
            key_json = as_json(dup_key)
            group = duplicate_groups.get(key_json)
            if group is None:
                group = hashlib.sha256(key_json.encode()).hexdigest()
                duplicate_groups[key_json] = group
        else:
            group = None

        flights.append((
            run_id, pos + 1,
            *(None if v is None else str(v) for v in (
                clean(row.get("id")), clean(row.get("ref_id")), clean(row.get("airlines_id")),
                clean(row.get("FLT_NUMBER")),
            )),
            None if pd.isna(row["FLT_DATE"]) else row["FLT_DATE"].date(),
            *(None if v is None else str(v) for v in (clean(row.get("ORI")), clean(row.get("DEST")))),
            bool(f["LENGKAP"]), f["ISI"], duplicate, bool(finding_values[pos]), group, as_json(display[pos]),
        ))

    summaries: list[tuple[Any, ...]] = [(run_id, "global", "global", None, None, as_json({
        k: report[k] for k in ("kpis", "metrics", "findings_total_by_airline")
    }))]
    for key, scope in (("scorecard", "airline"), ("daily", "day"), ("daily_by_airline", "day_airline")):
        for row in report[key]:
            airline = str(row["airline"]) if scope != "day" else None
            day = row["tanggal"] if scope != "airline" else None
            suffix = ":".join(str(v) for v in (day, airline) if v is not None)
            summaries.append((run_id, f"{scope}:{suffix}", scope, airline, day, as_json(row)))
    return flights, summaries
