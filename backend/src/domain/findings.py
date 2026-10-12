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
    # Urutan tetap dipakai untuk baris tampilan per record, bukan untuk
    # memilih satu masalah sebagai yang paling penting.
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
        # Semua masalah ditulis setara: tidak ada yang diberi peringkat
        # "utama". PRIORITY hanya urutan tampil yang tetap, bukan menilai
        # penting tidaknya satu masalah dibanding yang lain.
        problems = [p[2] for p in hits]
        any_invalid = any(p[1] == "Invalid" for p in hits)
        d = row["FLT_DATE"]
        tgl = f"{d.day:02d} {BULAN[d.month]}" if pd.notna(d) else "-"
        out.append({
            "title": f"{row['FLT_NUMBER']} - {tgl}",
            "flt_date": d.strftime("%Y-%m-%d") if pd.notna(d) else "",
            "detail": "; ".join(problems),
            "status": "Invalid" if any_invalid else "Warning",
            "airline": code,
            "route": f"{row['ORI']}-{row['DEST']}",
            "flags": [p[0] for p in hits],
            "problems": problems,
        })
    return out, {str(k): int(v) for k, v in totals.items()}


def build_valid(df, F):
    """Baris Valid dalam bentuk yang sama dengan temuan, untuk tab Valid.

    Record Valid tidak punya masalah, tetapi daftar ini dibutuhkan supaya tab
    Valid di Detail Temuan bisa menelusuri baris bersih per halaman dengan
    total yang sebenarnya. Duplikat tetap dikecualikan seperti kelas lain.
    """
    mask = F["VALID"] & ~F["DUP"]
    sub = df[mask].sort_values("FLT_DATE")
    out = []
    for idx, row in sub.iterrows():
        d = row["FLT_DATE"]
        tgl = f"{d.day:02d} {BULAN[d.month]}" if pd.notna(d) else "-"
        out.append({
            "title": f"{row['FLT_NUMBER']} - {tgl}",
            "flt_date": d.strftime("%Y-%m-%d") if pd.notna(d) else "",
            "detail": "Tidak ada masalah terdeteksi",
            "status": "Valid",
            "airline": row["airlines_id"],
            "route": f"{row['ORI']}-{row['DEST']}",
            "flags": [],
            "problems": [],
        })
    return out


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
