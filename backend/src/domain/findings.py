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
    # Sengaja paling akhir: hanya baris yang satu-satunya masalahnya PAXNAT
    # yang jadi punya temuan; baris lain tidak berpindah label utama.
    ("WARN_PAXNAT", "Warning", "Jumlah penumpang per kebangsaan kosong atau negatif"),
]


def build(df, F):
    """Semua temuan, terurut: invalid dulu, lalu tanggal menaik.

    Daftar lengkap dibutuhkan supaya Detail Temuan bisa dihalaman lembar per
    lembar dengan jumlah yang tepat (QG saja 7.926 baris). Basis simpannya cukup
    daftar lengkap; snapshot dan berkas riwayat cukup memakai sample().
    """
    mask = (F["HAS_INVALID"] | F["HAS_WARNING"]) & ~F["DUP"]
    sub = df[mask]
    Fsub = F.loc[sub.index]
    order = pd.DataFrame({"inv": Fsub["HAS_INVALID"], "tgl": sub["FLT_DATE"]})
    order = order.sort_values(["inv", "tgl"], ascending=[False, True]).index
    sub = sub.loc[order]
    Fsub = Fsub.loc[order]

    totals = sub["airlines_id"].value_counts().to_dict()
    out = []
    for idx, row in sub.iterrows():
        code = row["airlines_id"]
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
            "airline": code,
            "route": f"{row['ORI']}-{row['DEST']}",
            "flag": flag,
        })
    return out, {str(k): int(v) for k, v in totals.items()}


def sample(rows, per_airline=20):
    """Maksimal N baris pertama per maskapai, untuk snapshot dan berkas riwayat.

    Dipisah dari build() supaya tampilan utama bisa memakai daftar lengkap
    sedangkan berkas besar (snapshot yang di-commit, riwayat run) tetap ringan.
    """
    out, taken = [], {}
    for r in rows:
        code = r["airline"]
        if taken.get(code, 0) >= per_airline:
            continue
        taken[code] = taken.get(code, 0) + 1
        out.append(r)
    return out
