"""Build dashboard reports from checked rows without configuration or I/O."""

import pandas as pd

from domain import findings as findings_mod
from domain import insights as insights_mod
from domain import scorecard as scorecard_mod
from pipeline.rows import CheckedRows, Progress


def build(checked: CheckedRows, progress: Progress | None = None) -> dict:
    df, F, nat = checked.frame, checked.flags, checked.nationalities
    notify = progress or (lambda phase, pct: None)
    notify("Menghitung skor dan tren", 55)
    sc = scorecard_mod.build(df, F, nat)
    metrics = scorecard_mod.global_metrics(df, F)
    daily = scorecard_mod.daily(df, F)
    daily_by_airline = scorecard_mod.daily_by_airline(df, F)
    notify("Menyusun temuan", 70)
    finds, finds_by_airline = findings_mod.build(df, F, nat)
    valid_rows = findings_mod.build_valid(df, F, nat)
    notify("Menyusun insight", 85)
    insights = insights_mod.build(df, F, metrics, sc)

    base = ~F["DUP"]
    kpis = {
        "total": int(len(df)),
        "base": int(base.sum()),
        "lengkap": int((F["LENGKAP"] & base).sum()),
        "tidak_lengkap": int((~F["LENGKAP"] & base).sum()),
        "valid": int(((F["ISI"] == "Valid") & base).sum()),
        "tidak_sesuai": int(((F["ISI"] == "Tidak Sesuai") & base).sum()),
        "warning": int(((F["ISI"] == "Warning") & base).sum()),
        "duplikat": int(F["DUP"].sum()),
        "pax": int(df["PASSENGER_N"].sum()),
        "periode": f"{df['FLT_DATE'].min():%Y-%m}",
        "total_findings": int(((~F["LENGKAP"]) | (F["ISI"] != "Valid") | F["DUP"]).sum()),
    }

    # flag_counts dan nationality_top berupa kontainer utuh: dilewatkan
    # tanpa pengecekan NaN per angka.
    def _bersih(v):
        if isinstance(v, (dict, list)):
            return v
        return None if pd.isna(v) else v

    sc_rows = [{k: _bersih(v) for k, v in r.items()} for r in sc.to_dict("records")]

    # Stempel isi data: waktu pengiriman terakhir yang benar-benar ada di
    # rekaman (ref_id, Unix ms), bukan mtime berkas. Sama persis di copy
    # file mana pun, jadi artifact hasil build tetap deterministik.
    if "ref_id" in df.columns and pd.to_numeric(df["ref_id"], errors="coerce").notna().any():
        cap = pd.to_datetime(int(pd.to_numeric(df["ref_id"], errors="coerce").max()),
                             unit="ms", utc=True)
        sumber_stempel = cap.strftime("%Y-%m-%dT%H:%M:%SZ")
    else:
        sumber_stempel = ""

    return {
        "sumber_stempel": sumber_stempel,
        "kpis": kpis,
        "metrics": metrics,
        "daily": daily,
        "daily_by_airline": daily_by_airline,
        "scorecard": sc_rows,
        # Daftar lengkap (latest.json + halaman API) dan sampel ringan
        # (berkas riwayat + snapshot yang di-commit) disimpan terpisah.
        "findings": finds,
        "findings_sample": findings_mod.sample(finds),
        "findings_total_by_airline": finds_by_airline,
        # Tab Valid menelusuri baris bersih: daftar penuh untuk latest.json
        # dan halaman API, sampel ringan untuk riwayat dan snapshot.
        "valid_rows": valid_rows,
        "valid_sample": findings_mod.sample(valid_rows),
        "insights": insights,
    }
