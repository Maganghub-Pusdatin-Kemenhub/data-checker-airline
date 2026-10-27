from etl_trace import action

import pandas as pd

from domain.findings import PRIORITY
from domain.spec_rules import WARN_FLAGS

FLAG_COLS = [p[0] for p in PRIORITY]

METRIK = ["kelengkapan", "kesesuaian", "kewajaran", "keunikan"]


def runnable(F):
    """Subset rekaman yang pemeriksaannya benar-benar bisa dijalankan.

    Kesesuaian hanya bermakna bila minimal satu input aturan tertulis ada
    (durasi, rincian kebangsaan, atau salah satu field numerik). Kewajaran
    hanya bermakna bila minimal satu input kewajaran ada (PCF, jarak,
    kursi+penumpang, atau rincian). Rekaman tanpa input sama sekali
    dikeluarkan dari penyebut supaya tidak bisa "lolos" dengan mengosongkan
    data; bila subsetnya kosong, metriknya null (tidak tersedia), bukan 100.
    """
    ada_hour = ~F["MISS_HOUR"]
    ada_detail = ~F["MISS_DETAIL"]
    ada_num = ~F["MISS_DIST"] | ~F["MISS_PCF"] | ~F["MISS_SEAT"] | ~F["MISS_PAX"]
    run_sesuai = ada_hour | ada_detail | ada_num
    run_wajar = (~F["MISS_PCF"]) | (~F["MISS_DIST"]) | (~F["MISS_SEAT"] & ~F["MISS_PAX"]) | ada_detail
    return run_sesuai, run_wajar


def _metric_masks(F):
    """Mask tiap metrik; Kewajaran dihitung terpisah dari prioritas label Isi."""
    base = ~F["DUP"]
    run_sesuai, run_wajar = runnable(F)
    tidak_sesuai = F["ISI"] == "Tidak Sesuai"
    ada_warning = F[WARN_FLAGS].any(axis=1)
    return {
        "kelengkapan": (F["LENGKAP"] & base, base),
        "kesesuaian": ((~tidak_sesuai) & base & run_sesuai, base & run_sesuai),
        "kewajaran": (~ada_warning & base & run_wajar, base & run_wajar),
        "keunikan": (~F["DUP"], pd.Series(True, index=F.index)),
    }


def _count(passed, eligible):
    return {"passed": int(passed.sum()), "eligible": int(eligible.sum())}


def _round_ratio(numerator, denominator):
    """Bulatkan rasio bilangan bulat ke genap saat tepat setengah."""
    quotient, remainder = divmod(numerator, denominator)
    if remainder * 2 > denominator or (remainder * 2 == denominator and quotient % 2):
        quotient += 1
    return quotient


def metric_percentage(counts):
    if not counts["eligible"]:
        return None
    return _round_ratio(counts["passed"] * 1000, counts["eligible"]) / 10


def _values(metric_counts):
    values = {name: metric_percentage(metric_counts[name]) for name in METRIK}
    available = [value for value in values.values() if value is not None]
    tenths = sum(round(value * 10) for value in available)
    values["skor"] = _round_ratio(tenths, len(available)) / 10 if available else None
    return values


def _grouped_metric_counts(F, groupers):
    """Hitung pembilang dan penyebut per kelompok dengan kunci posisi baris."""
    masks = _metric_masks(F)
    key_cols = [f"_group_{i}" for i in range(len(groupers))]
    key_frame = pd.DataFrame(
        {name: series.to_numpy() for name, series in zip(key_cols, groupers)}
    )
    result = {}
    for metric, (passed, eligible) in masks.items():
        work = key_frame.copy()
        work["passed"] = passed.to_numpy(dtype=bool).astype(int)
        work["eligible"] = eligible.to_numpy(dtype=bool).astype(int)
        grouped = work.groupby(key_cols, sort=False, dropna=False)[["passed", "eligible"]].sum()
        for index, row in grouped.iterrows():
            key_values = index if isinstance(index, tuple) else (index,)
            key = tuple(key_values)
            result.setdefault(key, {})[metric] = {
                "passed": int(row["passed"]),
                "eligible": int(row["eligible"]),
            }
    return result


def _all_group_metrics(metric_counts):
    return {**_values(metric_counts), "metric_counts": metric_counts}


@action("domain.scorecard.build")
def build(df, F, nat=None):
    """Tabel mutu per maskapai + rincian flag + kode kebangsaan paling sering salah.

    Urutan baris deterministik: pax menurun, lalu kode maskapai menaik.
    """
    g = df["airlines_id"]
    base = ~F["DUP"]
    isi_valid = F["ISI"] == "Valid"
    tidak_sesuai = F["ISI"] == "Tidak Sesuai"
    tidak_wajar = F["ISI"] == "Warning"

    def grup(s):
        return s.groupby(g)

    sc = pd.DataFrame({
        "flights": g.value_counts(),
        "pax": df.groupby("airlines_id")["PASSENGER_N"].sum(),
        "lengkap": grup(F["LENGKAP"] & base).sum().astype(int),
        "tidak_lengkap": grup(~F["LENGKAP"] & base).sum().astype(int),
        "valid": grup(isi_valid & base).sum().astype(int),
        "tidak_sesuai": grup(tidak_sesuai & base).sum().astype(int),
        "warning": grup(tidak_wajar & base).sum().astype(int),
        "dup_rows": grup(F["DUP"]).sum().astype(int),
        "kelengkapan": float("nan"),
        "kesesuaian": float("nan"),
        "kewajaran": float("nan"),
        "keunikan": float("nan"),
    })
    counts_by_airline = _grouped_metric_counts(F, [g])
    for airline in sc.index:
        counts = counts_by_airline.get((airline,), {})
        for metric in METRIK:
            counts.setdefault(metric, {"passed": 0, "eligible": 0})
            sc.at[airline, metric] = metric_percentage(counts[metric])
    sc["skor"] = [_values(counts_by_airline[(airline,)])["skor"] for airline in sc.index]
    sc = sc.round(1)
    sc.index.name = "airline"
    out = sc.reset_index().sort_values(["pax", "airline"], ascending=[False, True],
                                       kind="mergesort")
    sejajar = pd.Index(out["airline"], name="airline")
    flag_counts = F[FLAG_COLS].groupby(df["airlines_id"]).sum().astype(int).reindex(sejajar)
    out["flag_counts"] = [
        {c: int(flag_counts.at[a, c]) for c in FLAG_COLS}
        for a in out["airline"]
    ]
    out["metric_counts"] = [
        counts_by_airline.get((airline,), {
            metric: {"passed": 0, "eligible": 0} for metric in METRIK
        })
        for airline in out["airline"]
    ]
    out["nationality_top"], out["nationality_bad_total"] = _nationality_top(
        df, nat, list(out["airline"]))
    return out


def _nationality_top(df, nat, airlines, top_n=5):
    """Kode kebangsaan yang salah paling sering per maskapai.

    Hanya entri yang gagal ISO2 yang dihitung; urutan deterministik: jumlah
    terbanyak dulu, lalu kode alfabetis (tie tidak boleh bergantung urutan
    kedatangan data).
    """
    if nat is None or len(nat) == 0:
        return [[] for _ in airlines], [0 for _ in airlines]
    salah = nat[~nat["spec_ok"]].copy()
    if salah.empty:
        return [[] for _ in airlines], [0 for _ in airlines]
    # idx menyimpan indeks baris asli agar rincian tetap sejajar setelah filter.
    salah["airline"] = salah["idx"].map(df["airlines_id"])
    hasil, total = {}, {}
    for airline, sub in salah.groupby("airline"):
        counts = sub["raw"].str.upper().replace("", "(kosong)").value_counts()
        urut = sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))[:top_n]
        hasil[airline] = [{"code": str(c), "entries": int(n)} for c, n in urut]
        total[airline] = int(len(sub))
    return (
        [hasil.get(a, []) for a in airlines],
        [total.get(a, 0) for a in airlines],
    )


@action("domain.scorecard.global_metrics")
def global_metrics(df, F):
    """Empat skor Rincian Skor: satu skor per penanda.

    Kelengkapan = porsi Lengkap; Kesesuaian = porsi bebas pelanggaran aturan
    tertulis; Kewajaran = porsi bebas masalah kewajaran (termasuk jumlah
    kebangsaan tidak cocok); Keunikan = porsi tanpa duplikat.
    """
    metric_counts = {
        name: _count(passed, eligible)
        for name, (passed, eligible) in _metric_masks(F).items()
    }
    return _all_group_metrics(metric_counts)


@action("domain.scorecard.daily")
def daily(df, F):
    day = df["FLT_DATE"].dt.date
    base = ~F["DUP"]
    grouped_counts = _grouped_metric_counts(F, [day])

    out = pd.DataFrame({
        "total": F.groupby(day).size(),
        "pax": df.groupby(day)["PASSENGER_N"].sum(),
        "lengkap": (F["LENGKAP"] & base).groupby(day).sum(),
        "tidak_lengkap": (~F["LENGKAP"] & base).groupby(day).sum(),
        "valid": ((F["ISI"] == "Valid") & base).groupby(day).sum(),
        "tidak_sesuai": ((F["ISI"] == "Tidak Sesuai") & base).groupby(day).sum(),
        "warning": ((F["ISI"] == "Warning") & base).groupby(day).sum(),
        "duplikat": F["DUP"].groupby(day).sum(),
        "kelengkapan": float("nan"),
        "kesesuaian": float("nan"),
        "kewajaran": float("nan"),
        "keunikan": float("nan"),
    }).reset_index().rename(columns={"FLT_DATE": "tanggal"})
    out["tanggal"] = out["tanggal"].astype(str)
    counts_by_day = {str(key[0]): value for key, value in grouped_counts.items()}
    out["metric_counts"] = [
        counts_by_day.get(tanggal, {
            metric: {"passed": 0, "eligible": 0} for metric in METRIK
        })
        for tanggal in out["tanggal"]
    ]
    for metric in METRIK:
        out[metric] = [
            metric_percentage(counts[metric]) for counts in out["metric_counts"]
        ]
    return _sanitize(out.round(1).to_dict("records"))


def _sanitize(rows):
    def bersih(value):
        if isinstance(value, dict):
            return {key: bersih(item) for key, item in value.items()}
        if isinstance(value, list):
            return [bersih(item) for item in value]
        return None if pd.isna(value) else value

    return [{k: bersih(v) for k, v in r.items()} for r in rows]


GRID_INT = ["total", "pax", "lengkap", "tidak_lengkap", "valid", "tidak_sesuai",
            "warning", "duplikat"]


@action("domain.scorecard.daily_by_airline")
def daily_by_airline(df, F):
    """Deret harian per maskapai: kolom sama seperti daily() plus kolom airline
    dan jumlah per flag tiap hari (bahan kartu kemunculan masalah per hari).

    Grid penuh (maskapai x tanggal): hari tanpa penerbangan tercatat total 0.
    Metrik persen sengaja NaN pada hari kosong supaya grafik tidak turun ke 0
    palsu; angka mark yang dihitung sudah mengecualikan duplikat, sama seperti
    kpis, jadi hitungan per maskapai konsisten dengan daftar temuan.
    """
    day = df["FLT_DATE"].dt.date
    grp = df["airlines_id"]
    base = ~F["DUP"]
    grouped_counts = _grouped_metric_counts(F, [grp, day])

    airlines = sorted(df["airlines_id"].dropna().unique())
    grid = pd.MultiIndex.from_product(
        [pd.Index(airlines, name="airlines_id"), pd.Index(sorted(day.dropna().unique()), name="tanggal")]
    )
    dasar = {
        "total": F.groupby([grp, day]).size(),
        "pax": df.groupby([grp, day])["PASSENGER_N"].sum(),
        "lengkap": (F["LENGKAP"] & base).groupby([grp, day]).sum(),
        "tidak_lengkap": (~F["LENGKAP"] & base).groupby([grp, day]).sum(),
        "valid": ((F["ISI"] == "Valid") & base).groupby([grp, day]).sum(),
        "tidak_sesuai": ((F["ISI"] == "Tidak Sesuai") & base).groupby([grp, day]).sum(),
        "warning": ((F["ISI"] == "Warning") & base).groupby([grp, day]).sum(),
        "duplikat": F["DUP"].groupby([grp, day]).sum(),
        "kelengkapan": float("nan"),
        "kesesuaian": float("nan"),
        "kewajaran": float("nan"),
        "keunikan": float("nan"),
    }
    for flag in FLAG_COLS:
        dasar["flag_" + flag.lower()] = F[flag].groupby([grp, day]).sum()
    out = pd.DataFrame(dasar).reindex(grid)
    out[GRID_INT] = out[GRID_INT].fillna(0).astype(int)
    for flag in FLAG_COLS:
        col = "flag_" + flag.lower()
        out[col] = out[col].fillna(0).astype(int)

    out = out.reset_index()
    out["tanggal"] = out["tanggal"].astype(str)
    out = out.rename(columns={"airlines_id": "airline"})
    out["metric_counts"] = [
        grouped_counts.get((airline, pd.Timestamp(tanggal).date()), {
            metric: {"passed": 0, "eligible": 0} for metric in METRIK
        })
        for airline, tanggal in zip(out["airline"], out["tanggal"])
    ]
    for metric in METRIK:
        out[metric] = [
            metric_percentage(counts[metric]) for counts in out["metric_counts"]
        ]
    kolom_flag = ["flag_" + f.lower() for f in FLAG_COLS]
    out = out[["airline", "tanggal"] + GRID_INT + METRIK + ["metric_counts"] + kolom_flag]
    return _sanitize(out.round(1).to_dict("records"))
