import pandas as pd

BULAN = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
         "Juli", "Agustus", "September", "Oktober", "November", "Desember"]

PRIORITY = [
    ("INV_PCF_ZERO", "Invalid", "Bobot rata-rata penumpang 0 kg (mustahil)"),
    ("INV_DIST_ZERO", "Invalid", "Jarak penerbangan 0 km (mustahil)"),
    ("WARN_MISS_DETAIL", "Warning", "Rincian kebangsaan penumpang tidak dikirim"),
    ("WARN_NAT", "Warning", "Kode kebangsaan tidak sesuai standar ISO2"),
    ("SUM_MISMATCH", "Warning", "Jumlah kebangsaan tidak sama dengan total penumpang"),
    ("WARN_MISS_DIST", "Warning", "Jarak penerbangan kosong"),
    ("WARN_MISS_PCF", "Warning", "Bobot penumpang (PCF) kosong"),
    ("WARN_HOUR_NULL", "Warning", "Durasi penerbangan kosong"),
    ("WARN_HOUR_MALF", "Warning", "Format durasi penerbangan tidak sesuai"),
]


def build(df, F, limit=60):
    mask = (F["HAS_INVALID"] | F["HAS_WARNING"]) & ~F["DUP"]
    sub = df[mask]
    Fsub = F.loc[sub.index]
    order = pd.DataFrame({"inv": Fsub["HAS_INVALID"], "tgl": sub["FLT_DATE"]})
    order = order.sort_values(["inv", "tgl"], ascending=[False, True]).index
    sub = sub.loc[order]
    Fsub = Fsub.loc[order]

    out = []
    for idx, row in sub.head(limit).iterrows():
        hits = [p for p in PRIORITY if Fsub.at[idx, p[0]]]
        if not hits:
            continue
        flag, status, reason = hits[0]
        extra = len(hits) - 1
        if extra:
            reason = f"{reason} (+{extra} masalah lain)"
        d = row["FLT_DATE"]
        tgl = f"{d.day:02d} {BULAN[d.month]}" if pd.notna(d) else "-"
        out.append({
            "title": f"{row['FLT_NUMBER']} - {tgl}",
            "flt_date": d.strftime("%Y-%m-%d") if pd.notna(d) else "",
            "detail": reason,
            "status": status,
            "airline": row["airlines_id"],
            "route": f"{row['ORI']}-{row['DEST']}",
            "flag": flag,
        })
    return out
