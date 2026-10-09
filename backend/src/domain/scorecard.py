import pandas as pd


def build(df, F):
    g = df["airlines_id"]
    kons = (1 - F.loc[F["DETAIL_PRESENT"], "SUM_MISMATCH"]
            .groupby(df.loc[F["DETAIL_PRESENT"], "airlines_id"]).mean()) * 100
    sc = pd.DataFrame({
        "flights": g.value_counts(),
        "pax": df.groupby("airlines_id")["PASSENGER_N"].sum(),
        "valid_pct": F["VALID"].groupby(g).mean() * 100,
        "warning_pct": F["HAS_WARNING"].groupby(g).mean() * 100,
        "invalid_pct": F["HAS_INVALID"].groupby(g).mean() * 100,
        "dup_rows": F["DUP"].groupby(g).sum().astype(int),
        "lengkap_pct": (F["PASS_M"] & F["DETAIL_PRESENT"]).groupby(g).mean() * 100,
        "validitas_pct": (~F["HAS_INVALID"] & F["NAT_ISO2"]).groupby(g).mean() * 100,
        "unik_pct": 100 - F["DUP"].groupby(g).mean() * 100,
    })
    sc["konsisten_pct"] = kons
    sc["skor"] = sc[["lengkap_pct", "validitas_pct", "konsisten_pct", "unik_pct"]].mean(axis=1)
    sc = sc.sort_values("pax", ascending=False).round(1)
    sc.index.name = "airline"
    return sc.reset_index()


def global_metrics(df, F):
    base = ~F["DUP"]
    det = base & F["DETAIL_PRESENT"]
    m = {
        "kelengkapan": float(round((F.loc[base, "PASS_M"] & F.loc[base, "DETAIL_PRESENT"]).mean() * 100, 1)),
        "validitas": float(round((~F.loc[base, "HAS_INVALID"] & F.loc[base, "NAT_ISO2"]).mean() * 100, 1)),
        "konsistensi": float(round((1 - F.loc[det, "SUM_MISMATCH"].mean()) * 100, 1)),
        "keunikan": float(round((1 - F["DUP"].mean()) * 100, 1)),
    }
    m["skor"] = float(round(sum(m.values()) / len(m), 1))
    return m


def daily(df, F):
    day = df["FLT_DATE"].dt.date
    det_idx = F.index[F["DETAIL_PRESENT"]]
    kons_day = (1 - F.loc[det_idx, "SUM_MISMATCH"].groupby(day.loc[det_idx]).mean()) * 100
    out = pd.DataFrame({
        "total": F.groupby(day).size(),
        "pax": df.groupby(day)["PASSENGER_N"].sum(),
        "valid": F["VALID"].groupby(day).sum(),
        "warning": (F["HAS_WARNING"] & ~F["HAS_INVALID"]).groupby(day).sum(),
        "invalid": F["HAS_INVALID"].groupby(day).sum(),
        "duplikat": F["DUP"].groupby(day).sum(),
        "kelengkapan": (F["PASS_M"] & F["DETAIL_PRESENT"]).groupby(day).mean() * 100,
        "validitas": (~F["HAS_INVALID"] & F["NAT_ISO2"]).groupby(day).mean() * 100,
        "keunikan": 100 - F["DUP"].groupby(day).mean() * 100,
        "konsistensi": kons_day,
    }).reset_index().rename(columns={"FLT_DATE": "tanggal"})
    out["tanggal"] = out["tanggal"].astype(str)
    return out.round(1).to_dict("records")


def _sanitize(rows):
    return [{k: (None if pd.isna(v) else v) for k, v in r.items()} for r in rows]


GRID_INT = ["total", "pax", "valid", "warning", "invalid", "duplikat"]


def daily_by_airline(df, F):
    """Deret harian per maskapai: kolom sama seperti daily() plus kolom airline.

    Sengaja memakai grid penuh (maskapai x tanggal): hari tanpa penerbangan
    ikut tercatat dengan total 0 supaya klien bisa memotong rentang langsung.
    Metrik persen sengaja dibiarkan NaN (bukan 0) pada hari kosong supaya tidak
    membuat grafik tiruan turun ke nol. Konsistensi tetap NaN untuk maskapai yang
    tidak pernah mengirim rincian kebangsaan (GA dan kawan-kawan), bukan 0.
    """
    day = df["FLT_DATE"].dt.date
    grp = df["airlines_id"]
    det_idx = F.index[F["DETAIL_PRESENT"]]
    kons = (1 - F.loc[det_idx, "SUM_MISMATCH"].groupby(
        [df.loc[det_idx, "airlines_id"], day.loc[det_idx]]).mean()) * 100

    airlines = sorted(df["airlines_id"].dropna().unique())
    grid = pd.MultiIndex.from_product(
        [pd.Index(airlines, name="airlines_id"), pd.Index(sorted(pd.unique(day)), name="tanggal")]
    )
    out = pd.DataFrame({
        "total": F.groupby([grp, day]).size(),
        "pax": df.groupby([grp, day])["PASSENGER_N"].sum(),
        "valid": F["VALID"].groupby([grp, day]).sum(),
        "warning": (F["HAS_WARNING"] & ~F["HAS_INVALID"]).groupby([grp, day]).sum(),
        "invalid": F["HAS_INVALID"].groupby([grp, day]).sum(),
        "duplikat": F["DUP"].groupby([grp, day]).sum(),
        "kelengkapan": (F["PASS_M"] & F["DETAIL_PRESENT"]).groupby([grp, day]).mean() * 100,
        "validitas": (~F["HAS_INVALID"] & F["NAT_ISO2"]).groupby([grp, day]).mean() * 100,
        "keunikan": 100 - F["DUP"].groupby([grp, day]).mean() * 100,
        "konsistensi": kons,
    }).reindex(grid)
    out[GRID_INT] = out[GRID_INT].fillna(0).astype(int)

    out = out.reset_index()
    out["tanggal"] = out["tanggal"].astype(str)
    out = out.rename(columns={"airlines_id": "airline"})
    out = out[["airline", "tanggal"] + GRID_INT +
            ["kelengkapan", "validitas", "keunikan", "konsistensi"]]
    return _sanitize(out.round(1).to_dict("records"))
