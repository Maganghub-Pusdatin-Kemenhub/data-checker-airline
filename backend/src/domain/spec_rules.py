
from etl_trace import action, span
import pandas as pd

from domain.nationalities import ISO2, map_nationality

NUM_COLS = ["DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]

# Tiga keluarga flag yang sejalan dengan taksonomi dua penanda:
# MISS_*   = penanda Kelengkapan (field wajib kosong)
# FORMAT_* = penanda Isi, aturan tertulis pedoman dilanggar
# WARN_*   = penanda Isi, penilaian kewajaran kami (tidak ada aturan tertulis)
MISS_FLAGS = ["MISS_FLT_NUMBER", "MISS_FLT_DATE", "MISS_ORI", "MISS_DEST",
              "MISS_DIST", "MISS_PCF", "MISS_HOUR", "MISS_SEAT", "MISS_PAX",
              "MISS_DETAIL", "MISS_PAXNAT"]
FORMAT_FLAGS = ["FORMAT_NAT", "FORMAT_HOUR", "FORMAT_NUM_DIST", "FORMAT_NUM_PCF",
                "FORMAT_NUM_SEAT", "FORMAT_NUM_PAX", "FORMAT_NUM_PAXNAT"]
WARN_FLAGS = ["WARN_PCF_ZERO", "WARN_DIST_ZERO", "WARN_PAX_OVER_SEAT",
              "WARN_SUM_MISMATCH", "WARN_PAXNAT_NEG"]


def _present(df, col):
    return df[col].notna() & (df[col].astype(str).str.strip() != "")


@action("domain.spec_rules.evaluate")
def evaluate(df):
    with span("domain.spec_rules.evaluate.loop_c"):
        for c in NUM_COLS:
            if c + "_N" not in df.columns:
                df[c + "_N"] = pd.to_numeric(df[c], errors="coerce")

    with span("domain.spec_rules.evaluate.f"):
        F = pd.DataFrame(index=df.index)
    with span("domain.spec_rules.evaluate.hour"):
        hour = df["AIRCRAFT_HOUR"].astype(str).str.strip()
    with span("domain.spec_rules.evaluate.hour_present"):
        hour_present = df["AIRCRAFT_HOUR"].notna() & (hour != "")

    # Penanda Kelengkapan. Field numerik yang terisi tetapi bukan angka dihitung
    # ADA (pelanggarannya FORMAT_NUM_*, bukan kelengkapan); yang kosong MISS_*.
    with span("domain.spec_rules.evaluate.f_miss_flt_number"):
        F["MISS_FLT_NUMBER"] = ~_present(df, "FLT_NUMBER")
    with span("domain.spec_rules.evaluate.f_miss_flt_date"):
        F["MISS_FLT_DATE"] = df["FLT_DATE"].isna()
    with span("domain.spec_rules.evaluate.f_miss_ori"):
        F["MISS_ORI"] = ~_present(df, "ORI")
    with span("domain.spec_rules.evaluate.f_miss_dest"):
        F["MISS_DEST"] = ~_present(df, "DEST")
    with span("domain.spec_rules.evaluate.f_miss_hour"):
        F["MISS_HOUR"] = ~hour_present
    with span("domain.spec_rules.evaluate.loop__nama_kolom"):
        for nama, kolom in (("DIST", "DISTANCE"), ("PCF", "PCF"),
                            ("SEAT", "PASSENGER_SEAT"), ("PAX", "PASSENGER")):
            F["MISS_" + nama] = ~_present(df, kolom)
            F["FORMAT_NUM_" + nama] = _present(df, kolom) & df[kolom + "_N"].isna()

    # Detail dianggap ada hanya bila benar-benar berisi minimal satu entri;
    # daftar kosong sama dengan tidak dikirim (masuk MISS_DETAIL).
    with span("domain.spec_rules.evaluate.detail"):
        detail = df["PASSENGER_DETAIL"]
    with span("domain.spec_rules.evaluate.jumlah_entri"):
        jumlah_entri = detail.apply(lambda d: len(d) if isinstance(d, list) else 0)
    with span("domain.spec_rules.evaluate.ada_detail"):
        ada_detail = detail.notna() & (jumlah_entri > 0)
    with span("domain.spec_rules.evaluate.f_miss_detail"):
        F["MISS_DETAIL"] = ~ada_detail

    with span("domain.spec_rules.evaluate.rows"):
        rows = []
    with span("domain.spec_rules.evaluate.loop__row_idx_det"):
        for row_idx, det in detail.items():
            if not isinstance(det, list):
                continue
            for d in det:
                pv = d.get("PAX_NATIONALITY")
                pax_present = pv is not None and str(pv).strip() not in ("", "nan", "NaN")
                rows.append({
                    "idx": row_idx,
                    "raw": str(d.get("NATIONALITY", "")).strip(),
                    "pax": pd.to_numeric(pv, errors="coerce"),
                    "pax_present": pax_present,
                    "pax_raw": str(pv).strip() if pax_present else "",
                })
    with span("domain.spec_rules.evaluate.nat"):
        nat = pd.DataFrame(rows)
    with span("domain.spec_rules.evaluate.check_nat_empty"):
        if nat.empty:
            nat = pd.DataFrame(columns=["idx", "raw", "pax", "pax_present", "pax_raw"])
    with span("domain.spec_rules.evaluate.nat_spec_ok"):
        nat["spec_ok"] = nat["raw"].str.upper().isin(ISO2)
    with span("domain.spec_rules.evaluate.nat_mapped"):
        nat["mapped"] = nat["raw"].map(map_nationality)
    with span("domain.spec_rules.evaluate.nat_pax_notnum"):
        nat["pax_notnum"] = nat["pax_present"] & nat["pax"].isna()
    with span("domain.spec_rules.evaluate.nat_pax_negatif"):
        nat["pax_negatif"] = nat["pax"].notna() & (nat["pax"] < 0)
    with span("domain.spec_rules.evaluate.nat_idx"):
        nat_idx = nat["idx"] if len(nat) else pd.Series(dtype=df.index.dtype)
    with span("domain.spec_rules.evaluate.iso_all"):
        iso_all = nat["spec_ok"].groupby(nat_idx).all().reindex(df.index).eq(True)
    with span("domain.spec_rules.evaluate.pax_all"):
        pax_all = nat["pax_present"].groupby(nat_idx).all().reindex(df.index).eq(True)
    with span("domain.spec_rules.evaluate.pax_notnum"):
        pax_notnum = nat["pax_notnum"].groupby(nat_idx).any().reindex(df.index).eq(True)
    with span("domain.spec_rules.evaluate.pax_neg"):
        pax_neg = nat["pax_negatif"].groupby(nat_idx).any().reindex(df.index).eq(True)

    # Penanda Isi: pelanggaran aturan tertulis. NATIONALITY kosong juga masuk
    # FORMAT_NAT karena aturan tertulisnya menuntut kode ISO2 pada field wajib.
    with span("domain.spec_rules.evaluate.f_format_nat"):
        F["FORMAT_NAT"] = ada_detail & ~iso_all
    with span("domain.spec_rules.evaluate.f_format_hour"):
        F["FORMAT_HOUR"] = hour_present & ~hour.str.match(r"^\d{2}:\d{2}$")
    with span("domain.spec_rules.evaluate.f_format_num_paxnat"):
        F["FORMAT_NUM_PAXNAT"] = ada_detail & pax_notnum
    with span("domain.spec_rules.evaluate.f_miss_paxnat"):
        F["MISS_PAXNAT"] = ada_detail & ~pax_all

    # Penanda Isi: kewajaran (jarak/PCF nol, penumpang melebihi kursi, jumlah
    # kebangsaan tidak cocok, jumlah per kebangsaan negatif).
    with span("domain.spec_rules.evaluate.f_warn_pcf_zero"):
        F["WARN_PCF_ZERO"] = df["PCF_N"].notna() & (df["PCF_N"] <= 0)
    with span("domain.spec_rules.evaluate.f_warn_dist_zero"):
        F["WARN_DIST_ZERO"] = df["DISTANCE_N"] == 0
    with span("domain.spec_rules.evaluate.f_warn_pax_over_seat"):
        F["WARN_PAX_OVER_SEAT"] = (df["PASSENGER_N"].notna() & df["PASSENGER_SEAT_N"].notna()
                                   & (df["PASSENGER_N"] > df["PASSENGER_SEAT_N"]))
    with span("domain.spec_rules.evaluate.f_warn_paxnat_neg"):
        F["WARN_PAXNAT_NEG"] = ada_detail & pax_neg

    with span("domain.spec_rules.evaluate.det_sum"):
        det_sum = (nat["pax"].groupby(nat_idx).sum().reindex(df.index)
                   if len(nat) else pd.Series(index=df.index, dtype=float))
    with span("domain.spec_rules.evaluate.f_warn_sum_mismatch"):
        F["WARN_SUM_MISMATCH"] = ada_detail & (det_sum.fillna(-1) != df["PASSENGER_N"])

    return F, nat
