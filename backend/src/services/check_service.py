from datetime import datetime

import config
import pandas as pd
import storage
from domain import findings as findings_mod
from domain import insights as insights_mod
from domain import labels
from domain import scorecard as scorecard_mod
from domain import spec_rules
from ingest import file_loader


def run_check(data_path=None, df=None, source="file", sample_per_airline=20):
    started = datetime.now().isoformat(timespec="seconds")
    if df is None:
        df = file_loader.load(data_path or config.DATA_FILE)

    F, _nat = spec_rules.evaluate(df)
    F = labels.classify(F)
    F["DUP"] = labels.duplicate_mask(df)

    sc = scorecard_mod.build(df, F)
    metrics = scorecard_mod.global_metrics(df, F)
    daily = scorecard_mod.daily(df, F)
    daily_by_airline = scorecard_mod.daily_by_airline(df, F)
    finds, finds_by_airline = findings_mod.build(df, F)
    insights = insights_mod.build(df, F, metrics, sc)

    base = ~F["DUP"]
    kpis = {
        "total": int(len(df)),
        "base": int(base.sum()),
        "valid": int((F["VALID"] & base).sum()),
        "warning": int((F["HAS_WARNING"] & ~F["HAS_INVALID"] & base).sum()),
        "warning_incl_invalid": int((F["HAS_WARNING"] & base).sum()),
        "invalid": int((F["HAS_INVALID"] & base).sum()),
        "duplikat": int(F["DUP"].sum()),
        "pax": int(df["PASSENGER_N"].sum()),
        "periode": f"{df['FLT_DATE'].min():%Y-%m}",
        "total_findings": int(((F["HAS_INVALID"] | F["HAS_WARNING"]) & base).sum()),
    }

    sc_rows = [{k: (None if pd.isna(v) else v) for k, v in r.items()} for r in sc.to_dict("records")]
    result = {
        "run_id": datetime.now().strftime("run-%Y%m%dT%H%M%S"),
        "started": started,
        "source": source,
        "kpis": kpis,
        "metrics": metrics,
        "daily": daily,
        "daily_by_airline": daily_by_airline,
        "scorecard": sc_rows,
        # Daftar lengkap (latest.json + halaman API) dan sampel ringan
        # (berkas riwayat + snapshot yang di-commit) disimpan terpisah.
        "findings": finds,
        "findings_sample": findings_mod.sample(finds, per_airline=sample_per_airline),
        "findings_total_by_airline": finds_by_airline,
        "insights": insights,
    }
    path = storage.save_result(result)
    result["results_file"] = str(path)
    return result
