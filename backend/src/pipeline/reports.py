"""Build dashboard reports from checked rows without configuration or I/O."""

from etl_trace import action, span

import pandas as pd

from domain import findings as findings_mod
from domain import insights as insights_mod
from domain import scorecard as scorecard_mod
from pipeline.rows import CheckedRows, Progress


@action("pipeline.reports.build")
def build(checked: CheckedRows, progress: Progress | None = None) -> dict:
    with span("pipeline.reports.build.df_f_nat"):
        df, F, nat = checked.frame, checked.flags, checked.nationalities
    with span("pipeline.reports.build.notify"):
        notify = progress or (lambda phase, pct: None)
    with span("pipeline.reports.build.notify_2"):
        notify("Menghitung skor dan tren", 55)
    with span("pipeline.reports.build.sc"):
        sc = scorecard_mod.build(df, F, nat)
    with span("pipeline.reports.build.metrics"):
        metrics = scorecard_mod.global_metrics(df, F)
    with span("pipeline.reports.build.daily"):
        daily = scorecard_mod.daily(df, F)
    with span("pipeline.reports.build.daily_by_airline"):
        daily_by_airline = scorecard_mod.daily_by_airline(df, F)
    with span("pipeline.reports.build.notify_7"):
        notify("Menyusun temuan", 70)
    with span("pipeline.reports.build.finds_finds_by_airline"):
        finds, finds_by_airline = findings_mod.build(df, F, nat)
    with span("pipeline.reports.build.valid_rows"):
        valid_rows = findings_mod.build_valid(df, F, nat)
    with span("pipeline.reports.build.notify_10"):
        notify("Menyusun insight", 85)
    with span("pipeline.reports.build.insights"):
        insights = insights_mod.build(df, F, metrics, sc)

    with span("pipeline.reports.build.base"):
        base = ~F["DUP"]
    with span("pipeline.reports.build.kpis"):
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

    with span("pipeline.reports.build.sc_rows"):
        sc_rows = [{k: _bersih(v) for k, v in r.items()} for r in sc.to_dict("records")]

    # Stempel isi data: waktu pengiriman terakhir yang benar-benar ada di
    # rekaman (ref_id, Unix ms), bukan mtime berkas. Sama persis di copy
    # file mana pun, jadi artifact hasil build tetap deterministik.
    with span("pipeline.reports.build.check__ref_id_in_df_columns_and_pd_to_numeric_df_ref_id_erro"):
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
        # Laporan lengkap dipakai writer MySQL; sampel dipertahankan
        # untuk adapter lama yang belum dihapus, bukan fallback dasbor.
        "findings": finds,
        "findings_sample": findings_mod.sample(finds),
        "findings_total_by_airline": finds_by_airline,
        # Tab Valid menelusuri baris bersih; daftar penuh dipakai writer,
        # sedangkan sampel tetap tersedia bagi adapter lama.
        "valid_rows": valid_rows,
        "valid_sample": findings_mod.sample(valid_rows),
        "insights": insights,
    }
