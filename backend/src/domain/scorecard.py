import pandas as pd

from domain.findings import PRIORITY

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


def _share(s, base):
    """Persentase dari basis yang dipilih; 0 basis berarti NaN (bukan 0)."""
    if not base.any():
        return float("nan")
    return float(round(s[base].mean() * 100, 1))


def build(df, F, nat=None):
    """Tabel mutu per maskapai + rincian flag + kode kebangsaan paling sering salah.

    Urutan baris deterministik: pax menurun, lalu kode maskapai menaik.
    """
    g = df["airlines_id"]
    base = ~F["DUP"]
    run_sesuai, run_wajar = runnable(F)
    isi_valid = F["ISI"] == "Valid"
    tidak_sesuai = F["ISI"] == "Tidak Sesuai"
    tidak_wajar = F["ISI"] == "Warning"

    def grup(s):
        return s.groupby(g)

    def bagian(mask, subset):
        num = (mask & subset).groupby(g).sum()
        den = subset.groupby(g).sum().replace(0, float("nan"))
        return num / den * 100

    sc = pd.DataFrame({
        "flights": g.value_counts(),
        "pax": df.groupby("airlines_id")["PASSENGER_N"].sum(),
        "lengkap": grup(F["LENGKAP"] & base).sum().astype(int),
        "tidak_lengkap": grup(~F["LENGKAP"] & base).sum().astype(int),
        "valid": grup(isi_valid & base).sum().astype(int),
        "tidak_sesuai": grup(tidak_sesuai & base).sum().astype(int),
        "warning": grup(tidak_wajar & base).sum().astype(int),
        "dup_rows": grup(F["DUP"]).sum().astype(int),
        "kelengkapan": grup(F["LENGKAP"] & base).sum() / grup(base).sum() * 100,
        "kesesuaian": bagian((~tidak_sesuai) & base, base & run_sesuai),
        "kewajaran": bagian((~tidak_wajar) & base, base & run_wajar),
        "keunikan": 100 - grup(F["DUP"]).mean() * 100,
    })
    sc["skor"] = sc[METRIK].mean(axis=1)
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
    # idx = posisi baris; ambil maskapai lewat posisi supaya aman terhadap
    # indeks non-berurutan (mis. hasil potongan backfill).
    kode_maskapai = df["airlines_id"].to_numpy()
    salah["airline"] = kode_maskapai[salah["idx"].to_numpy()]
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


def global_metrics(df, F):
    """Empat skor Rincian Skor: satu skor per penanda.

    Kelengkapan = porsi Lengkap; Kesesuaian = porsi bebas pelanggaran aturan
    tertulis; Kewajaran = porsi bebas masalah kewajaran (termasuk jumlah
    kebangsaan tidak cocok); Keunikan = porsi tanpa duplikat.
    """
    base = ~F["DUP"]
    run_sesuai, run_wajar = runnable(F)
    m = {
        "kelengkapan": _share(F["LENGKAP"], base),
        "kesesuaian": _share(F["ISI"] != "Tidak Sesuai", base & run_sesuai),
        "kewajaran": _share(F["ISI"] != "Warning", base & run_wajar),
        "keunikan": float(round((~F["DUP"]).mean() * 100, 1)),
    }
    bagian = [v for v in m.values() if v is not None and not pd.isna(v)]
    m["skor"] = float(round(sum(bagian) / len(bagian), 1)) if bagian else None
    return m


def daily(df, F):
    day = df["FLT_DATE"].dt.date
    base = ~F["DUP"]
    run_sesuai, run_wajar = runnable(F)
    tidak_sesuai = F["ISI"] == "Tidak Sesuai"
    tidak_wajar = F["ISI"] == "Warning"

    def bagian(mask, subset):
        num = (mask & subset).groupby(day).sum()
        den = subset.groupby(day).sum().replace(0, float("nan"))
        return num / den * 100

    out = pd.DataFrame({
        "total": F.groupby(day).size(),
        "pax": df.groupby(day)["PASSENGER_N"].sum(),
        "lengkap": (F["LENGKAP"] & base).groupby(day).sum(),
        "tidak_lengkap": (~F["LENGKAP"] & base).groupby(day).sum(),
        "valid": ((F["ISI"] == "Valid") & base).groupby(day).sum(),
        "tidak_sesuai": ((F["ISI"] == "Tidak Sesuai") & base).groupby(day).sum(),
        "warning": ((F["ISI"] == "Warning") & base).groupby(day).sum(),
        "duplikat": F["DUP"].groupby(day).sum(),
        "kelengkapan": (F["LENGKAP"] & base).groupby(day).sum() / base.groupby(day).sum() * 100,
        "kesesuaian": bagian((~tidak_sesuai) & base, base & run_sesuai),
        "kewajaran": bagian((~tidak_wajar) & base, base & run_wajar),
        "keunikan": 100 - F["DUP"].groupby(day).mean() * 100,
    }).reset_index().rename(columns={"FLT_DATE": "tanggal"})
    out["tanggal"] = out["tanggal"].astype(str)
    return out.round(1).to_dict("records")


def _sanitize(rows):
    return [{k: (None if pd.isna(v) else v) for k, v in r.items()} for r in rows]


GRID_INT = ["total", "pax", "lengkap", "tidak_lengkap", "valid", "tidak_sesuai",
            "warning", "duplikat"]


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
    run_sesuai, run_wajar = runnable(F)
    tidak_sesuai = F["ISI"] == "Tidak Sesuai"
    tidak_wajar = F["ISI"] == "Warning"

    def bagian(mask, subset):
        num = (mask & subset).groupby([grp, day]).sum()
        den = subset.groupby([grp, day]).sum().replace(0, float("nan"))
        return num / den * 100

    airlines = sorted(df["airlines_id"].dropna().unique())
    grid = pd.MultiIndex.from_product(
        [pd.Index(airlines, name="airlines_id"), pd.Index(sorted(pd.unique(day)), name="tanggal")]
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
        "kelengkapan": (F["LENGKAP"] & base).groupby([grp, day]).sum() / base.groupby([grp, day]).sum() * 100,
        "kesesuaian": bagian((~tidak_sesuai) & base, base & run_sesuai),
        "kewajaran": bagian((~tidak_wajar) & base, base & run_wajar),
        "keunikan": 100 - F["DUP"].groupby([grp, day]).mean() * 100,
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
    kolom_flag = ["flag_" + f.lower() for f in FLAG_COLS]
    out = out[["airline", "tanggal"] + GRID_INT + METRIK + kolom_flag]
    return _sanitize(out.round(1).to_dict("records"))
