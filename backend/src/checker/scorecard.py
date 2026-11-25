from collections.abc import Hashable, Mapping, Sequence
from typing import Any, cast

import pandas as pd

from checker.findings import PRIORITY
from checker.spec_rules import WARN_FLAGS
from etl_trace import span

# --- CONSTANTS ---

FLAG_COLS = [item[0] for item in PRIORITY]
METRICS = ["kelengkapan", "kesesuaian", "kewajaran", "keunikan"]
GRID_INT = ["total", "pax", "lengkap", "tidak_lengkap", "valid", "tidak_sesuai", "warning", "duplikat"]


# --- METRIC MASKS & ROUNDING ---

# Function to compute eligibility masks for conformity and reasonableness, because empty subsets must not divide by zero
def runnable_masks(flags: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    has_hour = ~flags["MISS_HOUR"]
    has_detail = ~flags["MISS_DETAIL"]
    has_num = ~flags["MISS_DIST"] | ~flags["MISS_PCF"] | ~flags["MISS_SEAT"] | ~flags["MISS_PAX"]
    run_conformity = has_hour | has_detail | has_num
    run_reasonableness = (~flags["MISS_PCF"]) | (~flags["MISS_DIST"]) | (~flags["MISS_SEAT"] & ~flags["MISS_PAX"]) | has_detail
    return run_conformity, run_reasonableness


# Function to build (passed, eligible) boolean masks per metric, because percentages stay independent across rules
def _metric_masks(flags: pd.DataFrame) -> dict[str, tuple[pd.Series, pd.Series]]:
    # Reasonableness ignores ISI precedence so format errors never hide internal warnings
    base = ~flags["DUP"]
    run_conformity, run_reasonableness = runnable_masks(flags)
    non_conforming = flags["ISI"] == "Tidak Sesuai"
    has_warning = flags[WARN_FLAGS].any(axis=1)
    return {
        "kelengkapan": (flags["LENGKAP"] & base, base),
        "kesesuaian": ((~non_conforming) & base & run_conformity, base & run_conformity),
        "kewajaran": (~has_warning & base & run_reasonableness, base & run_reasonableness),
        "keunikan": (~flags["DUP"], pd.Series(True, index=flags.index)),
    }


# Function to divide integers with half-to-even rounding, because binary floats drift on exact .x5 ties
def _round_ratio(numerator: int, denominator: int) -> int:
    quotient, remainder = divmod(numerator, denominator)
    if remainder * 2 > denominator or (remainder * 2 == denominator and quotient % 2):
        quotient += 1                         # round half-way ties toward nearest even integer
    return quotient


# Function to convert passed/eligible counts to a 1-decimal percentage, because 0 eligible means unavailable
def metric_percentage(counts: dict[str, int]) -> float | None:
    if not counts["eligible"]:
        return None
    return _round_ratio(counts["passed"] * 1000, counts["eligible"]) / 10  # scale by 1000 for 1-decimal tenths


# Function to average available metric percentages into the composite score, because missing metrics drop from weight
def _metric_values(metric_counts: dict[str, dict[str, int]]) -> dict[str, float | None]:
    values: dict[str, float | None] = {name: metric_percentage(metric_counts[name]) for name in METRICS}
    available = [val for val in values.values() if val is not None]
    tenths = sum(round(val * 10) for val in available)
    values["skor"] = _round_ratio(tenths, len(available)) / 10 if available else None
    return values


# --- AGGREGATION HELPERS ---

# Function to sum passed and eligible counts per group key, because airlines and days roll up from exact counts
def _grouped_counts(flags: pd.DataFrame, groupers: list[Any]) -> dict[tuple[Any, ...], dict[str, dict[str, int]]]:
    masks = _metric_masks(flags)
    key_cols = [f"_group_{i}" for i in range(len(groupers))]
    key_frame = pd.DataFrame({name: series.to_numpy() for name, series in zip(key_cols, groupers)})
    result: dict[tuple[Any, ...], dict[str, dict[str, int]]] = {}
    for metric, (passed, eligible) in masks.items():
        work = key_frame.copy()
        work["passed"] = passed.to_numpy(dtype=bool).astype(int)
        work["eligible"] = eligible.to_numpy(dtype=bool).astype(int)
        grouped = work.groupby(key_cols, sort=False, dropna=False)[["passed", "eligible"]].sum()
        for index, row in grouped.iterrows():
            key = cast(tuple[Any, ...], index) if isinstance(index, tuple) else (index,)
            result.setdefault(key, {})[metric] = {
                "passed": int(row["passed"]),
                "eligible": int(row["eligible"]),
            }
    return result


# Function to build base grouped count columns, because scorecard, daily, and daily_by_airline share the same layout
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
        "kelengkapan": float("nan"),
        "kesesuaian": float("nan"),
        "kewajaran": float("nan"),
        "keunikan": float("nan"),
    }


# Function to create zeroed metric counters, because sparse grid cells still need explicit passed/eligible keys
def _empty_counts() -> dict[str, dict[str, int]]:
    return {metric: {"passed": 0, "eligible": 0} for metric in METRICS}


# Function to attach computed metric columns and raw counts onto a summary table, because tables share all 4 metrics
def _attach_metrics(table: pd.DataFrame, counts_series: list[dict[str, dict[str, int]]]) -> None:
    table["metric_counts"] = counts_series
    for metric in METRICS:
        table[metric] = [metric_percentage(counts[metric]) for counts in counts_series]


# Function to convert NaN values inside summary records to None recursively, because strict JSON forbids NaN
def _replace_nan(rows: Sequence[Mapping[Hashable, Any]]) -> list[dict[str, Any]]:
    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: clean(v) for k, v in cast(dict[Any, Any], value).items()}
        if isinstance(value, list):
            return [clean(v) for v in cast(list[Any], value)]
        return None if pd.isna(value) else value

    return [{str(k): clean(v) for k, v in row.items()} for row in rows]


# Function to rank top invalid nationality codes per airline, because scorecards surface common ISO2 mistakes
def _nationality_top(
    flights: pd.DataFrame, nationalities: pd.DataFrame | None, airlines: list[str], top_n: int = 5,
) -> tuple[list[list[dict[str, Any]]], list[int]]:
    if nationalities is None or len(nationalities) == 0:
        return [[] for _ in airlines], [0 for _ in airlines]
    bad = nationalities[~nationalities["spec_ok"]].copy()
    if bad.empty:
        return [[] for _ in airlines], [0 for _ in airlines]

    bad["airline"] = bad["idx"].map(flights["airlines_id"])
    top_map: dict[Any, list[dict[str, Any]]] = {}
    total_map: dict[Any, int] = {}
    for airline, sub in bad.groupby("airline"):
        counts = sub["raw"].str.upper().replace("", "(kosong)").value_counts()
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))[:top_n]
        top_map[airline] = [{"code": str(code), "entries": int(cnt)} for code, cnt in ordered]
        total_map[airline] = len(sub)
    return [top_map.get(a, []) for a in airlines], [total_map.get(a, 0) for a in airlines]


# --- PUBLIC BUILDERS ---

# Function to build the per-airline scorecard DataFrame, because admin views compare airline scores and flag totals
def build(flights: pd.DataFrame, flags: pd.DataFrame, nationalities: pd.DataFrame | None = None) -> pd.DataFrame:
    with span("checker.scorecard.build"):
        airlines = flights["airlines_id"]
        scorecard = pd.DataFrame(_summary_columns(flights, flags, airlines, "flights", "dup_rows"))
        counts_by_airline = _grouped_counts(flags, [airlines])

        # This part fills each airline's metric percentages and composite score
        for airline in scorecard.index:
            counts = counts_by_airline.get((airline,), {})
            for metric in METRICS:
                counts.setdefault(metric, {"passed": 0, "eligible": 0})
                scorecard.at[airline, metric] = metric_percentage(counts[metric])
        scorecard["skor"] = [_metric_values(counts_by_airline[(airline,)])["skor"] for airline in scorecard.index]

        # This part sorts airlines by passenger volume and attaches flag/nationality breakdowns
        scorecard = scorecard.round(1)
        scorecard.index.name = "airline"
        out = scorecard.reset_index().sort_values(["pax", "airline"], ascending=[False, True], kind="mergesort")
        aligned = pd.Index(out["airline"], name="airline")
        flag_counts = flags[FLAG_COLS].groupby(airlines).sum().astype(int).reindex(aligned)
        out["flag_counts"] = [{col: int(flag_counts.at[a, col]) for col in FLAG_COLS} for a in out["airline"]]
        out["metric_counts"] = [counts_by_airline.get((a,), _empty_counts()) for a in out["airline"]]
        out["nationality_top"], out["nationality_bad_total"] = _nationality_top(flights, nationalities, list(out["airline"]))
        return out


# Function to compute global metrics and counts across all rows, because overview KPIs aggregate at report level
def global_metrics(flights: pd.DataFrame, flags: pd.DataFrame) -> dict[str, Any]:
    with span("checker.scorecard.global_metrics"):
        metric_counts = {
            name: {"passed": int(passed.sum()), "eligible": int(eligible.sum())}
            for name, (passed, eligible) in _metric_masks(flags).items()
        }
        return {**_metric_values(metric_counts), "metric_counts": metric_counts}


# Function to aggregate metrics and flight counts per day, because trend charts plot daily totals
def daily(flights: pd.DataFrame, flags: pd.DataFrame) -> list[dict[str, Any]]:
    with span("checker.scorecard.daily"):
        day = flights["FLT_DATE"].dt.date
        grouped_counts = _grouped_counts(flags, [day])
        out = pd.DataFrame(_summary_columns(flights, flags, day, "total", "duplikat"))
        out = out.reset_index().rename(columns={"FLT_DATE": "tanggal"})
        out["tanggal"] = out["tanggal"].astype(str)
        counts_by_day = {str(key[0]): val for key, val in grouped_counts.items()}
        _attach_metrics(out, [counts_by_day.get(t, _empty_counts()) for t in out["tanggal"]])
        return _replace_nan(out.round(1).to_dict("records"))


# Function to aggregate metrics and flags on a complete airline x day grid, because airline filters slice by date
def daily_by_airline(flights: pd.DataFrame, flags: pd.DataFrame) -> list[dict[str, Any]]:
    with span("checker.scorecard.daily_by_airline"):
        day = flights["FLT_DATE"].dt.date
        airlines_col = flights["airlines_id"]
        grouped_counts = _grouped_counts(flags, [airlines_col, day])

        # This part builds the full (airline, day) product grid so empty days still appear with zeros
        airlines = sorted(airlines_col.dropna().unique())
        grid = pd.MultiIndex.from_product([
            pd.Index(airlines, name="airlines_id"),
            pd.Index(sorted(day.dropna().unique()), name="tanggal"),
        ])
        columns = _summary_columns(flights, flags, [airlines_col, day], "total", "duplikat")
        for flag in FLAG_COLS:
            columns["flag_" + flag.lower()] = flags[flag].groupby([airlines_col, day]).sum()
        out = pd.DataFrame(columns).reindex(grid)
        out[GRID_INT] = out[GRID_INT].fillna(0).astype(int)
        flag_cols_lower = ["flag_" + flag.lower() for flag in FLAG_COLS]
        for col in flag_cols_lower:
            out[col] = out[col].fillna(0).astype(int)

        # This part restores flat column order and joins metric percentages per grid cell
        out = out.reset_index().rename(columns={"airlines_id": "airline"})
        out["tanggal"] = out["tanggal"].astype(str)
        _attach_metrics(
            out,
            [
                grouped_counts.get((airline, pd.Timestamp(tanggal).date()), _empty_counts())
                for airline, tanggal in zip(out["airline"], out["tanggal"])
            ],
        )
        out = out[["airline", "tanggal"] + GRID_INT + METRICS + ["metric_counts"] + flag_cols_lower]
        return _replace_nan(out.round(1).to_dict("records"))
