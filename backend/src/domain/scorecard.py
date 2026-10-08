import pandas as pd


def build(df, F):
    g = df["airlines_id"]
    sc = pd.DataFrame({
        "flights": g.value_counts(),
        "pax": df.groupby("airlines_id")["PASSENGER_N"].sum(),
        "valid_pct": F["VALID"].groupby(g).mean() * 100,
        "warning_pct": F["HAS_WARNING"].groupby(g).mean() * 100,
        "invalid_pct": F["HAS_INVALID"].groupby(g).mean() * 100,
        "dup_rows": F["DUP"].groupby(g).sum().astype(int),
        "lengkap_pct": F["PASS_M"].groupby(g).mean() * 100,
        "konsisten_pct": (1 - F["SUM_MISMATCH"].groupby(g).mean()) * 100,
    })
    sc["skor"] = (
        sc["lengkap_pct"]
        + (100 - sc["invalid_pct"])
        + sc["konsisten_pct"]
        + (100 - sc["dup_rows"] / sc["flights"] * 100)
    ) / 4
    sc = sc.sort_values("pax", ascending=False).round(1)
    sc.index.name = "airline"
    return sc.reset_index()


def global_metrics(df, F):
    base = ~F["DUP"]
    det = base & F["DETAIL_PRESENT"]
    rid = pd.to_datetime(pd.to_numeric(df["ref_id"], errors="coerce"), unit="ms", errors="coerce")
    dep = pd.to_datetime(pd.to_numeric(df["id"].str.extract(r"\.(\d+)$", expand=False), errors="coerce"), unit="s", errors="coerce")
    return {
        "kelengkapan": float(round(F.loc[base, "PASS_M"].mean() * 100, 1)),
        "validitas": float(round((1 - F.loc[base, "HAS_INVALID"].mean()) * 100, 1)),
        "konsistensi": float(round((1 - F.loc[det, "SUM_MISMATCH"].mean()) * 100, 1)),
        "keunikan": float(round((1 - F["DUP"].mean()) * 100, 1)),
        "ketepatan_waktu": float(round((rid < dep).mean() * 100, 1)),
    }


def daily(df, F):
    day = df["FLT_DATE"].dt.date
    out = pd.DataFrame({
        "total": F.groupby(day).size(),
        "pax": df.groupby(day)["PASSENGER_N"].sum(),
        "valid": F["VALID"].groupby(day).sum(),
        "warning": (F["HAS_WARNING"] & ~F["HAS_INVALID"]).groupby(day).sum(),
        "invalid": F["HAS_INVALID"].groupby(day).sum(),
        "duplikat": F["DUP"].groupby(day).sum(),
        "kelengkapan": F["PASS_M"].groupby(day).mean() * 100,
        "konsistensi": (1 - F["SUM_MISMATCH"].groupby(day).mean()) * 100,
    }).reset_index().rename(columns={"FLT_DATE": "tanggal"})
    out["tanggal"] = out["tanggal"].astype(str)
    return out.round(1).to_dict("records")
