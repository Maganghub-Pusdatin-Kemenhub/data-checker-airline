import pandas as pd

from domain.nationalities import ISO2, map_nationality

NUM_COLS = ["DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]
MANDATORY = ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST", "DISTANCE", "PCF",
             "PASSENGER_SEAT", "PASSENGER", "AIRCRAFT_HOUR"]


def _present(df, col):
    return df[col].notna() & (df[col].astype(str).str.strip() != "")


def evaluate(df):
    for c in NUM_COLS:
        if c + "_N" not in df.columns:
            df[c + "_N"] = pd.to_numeric(df[c], errors="coerce")

    F = pd.DataFrame(index=df.index)
    F["FLT_NUMBER"] = _present(df, "FLT_NUMBER")
    F["FLT_DATE"] = df["FLT_DATE"].notna()
    F["ORI"] = _present(df, "ORI")
    F["DEST"] = _present(df, "DEST")
    F["DISTANCE"] = df["DISTANCE_N"].notna()
    F["PCF"] = df["PCF_N"].notna()
    F["PASSENGER_SEAT"] = df["PASSENGER_SEAT_N"].notna()
    F["PASSENGER"] = df["PASSENGER_N"].notna()
    F["AIRCRAFT_HOUR"] = df["AIRCRAFT_HOUR"].astype(str).str.strip().str.match(r"^\d{2}:\d{2}$")
    F["DETAIL_PRESENT"] = df["PASSENGER_DETAIL"].notna()

    rows = []
    for idx, det in enumerate(df["PASSENGER_DETAIL"]):
        if det is None:
            continue
        for d in det:
            rows.append({
                "idx": idx,
                "raw": str(d.get("NATIONALITY", "")).strip(),
                "pax": pd.to_numeric(d.get("PAX_NATIONALITY"), errors="coerce"),
            })
    nat = pd.DataFrame(rows)
    nat["spec_ok"] = nat["raw"].str.upper().isin(ISO2)
    nat["mapped"] = nat["raw"].map(map_nationality)
    nat["pax_ok"] = nat["pax"].notna() & (nat["pax"] >= 0)
    iso_all = nat.groupby("idx")["spec_ok"].all().reindex(df.index).eq(True)
    pax_all = nat.groupby("idx")["pax_ok"].all().reindex(df.index).eq(True)
    F["NAT_ISO2"] = F["DETAIL_PRESENT"] & iso_all

    hour = df["AIRCRAFT_HOUR"].astype(str).str.strip()
    hour_present = df["AIRCRAFT_HOUR"].notna() & (hour != "")
    F["INV_PCF_ZERO"] = df["PCF_N"].notna() & (df["PCF_N"] <= 0)
    F["INV_DIST_ZERO"] = df["DISTANCE_N"] == 0
    F["WARN_MISS_DIST"] = df["DISTANCE_N"].isna()
    F["WARN_MISS_PCF"] = df["PCF_N"].isna()
    F["WARN_HOUR_NULL"] = ~hour_present
    F["WARN_HOUR_MALF"] = hour_present & ~hour.str.match(r"^\d{2}:\d{2}$")
    F["HOUR_NEGATIVE"] = hour.str.contains("-", regex=False)
    F["WARN_MISS_DETAIL"] = ~F["DETAIL_PRESENT"]
    F["WARN_NAT"] = F["DETAIL_PRESENT"] & ~iso_all
    F["WARN_PAXNAT"] = F["DETAIL_PRESENT"] & ~pax_all
    F["PASS_M"] = F[MANDATORY].all(axis=1)

    det_sum = nat.groupby("idx")["pax"].sum().reindex(df.index)
    F["SUM_MISMATCH"] = F["DETAIL_PRESENT"] & (det_sum.fillna(-1) != df["PASSENGER_N"])

    return F, nat
