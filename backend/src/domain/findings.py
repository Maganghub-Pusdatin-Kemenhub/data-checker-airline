import pandas as pd

BULAN = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
         "Juli", "Agustus", "September", "Oktober", "November", "Desember"]

# Urutan tampil tetap: keluarga Kelengkapan dulu, lalu Kesesuaian, lalu
# Kewajaran. Ini hanya urutan tampilan baris, bukan peringkat kepentingan;
# semua masalah pada satu baris tetap ditulis setara.
PRIORITY = [
    ("MISS_FLT_NUMBER", "Nomor penerbangan kosong"),
    ("MISS_FLT_DATE", "Tanggal penerbangan kosong atau tidak terbaca"),
    ("MISS_ORI", "Kode bandara asal kosong"),
    ("MISS_DEST", "Kode bandara tujuan kosong"),
    ("MISS_DIST", "Jarak penerbangan kosong"),
    ("MISS_PCF", "Bobot penumpang (PCF) kosong"),
    ("MISS_HOUR", "Durasi penerbangan kosong"),
    ("MISS_SEAT", "Jumlah kursi kosong"),
    ("MISS_PAX", "Jumlah penumpang kosong"),
    ("MISS_DETAIL", "Rincian kebangsaan penumpang tidak dikirim"),
    ("MISS_PAXNAT", "Jumlah penumpang per kebangsaan kosong"),
    ("FORMAT_NAT", "Kode kebangsaan tidak sesuai standar ISO2"),
    ("FORMAT_HOUR", "Format durasi penerbangan tidak sesuai HH:MM"),
    ("FORMAT_NUM_DIST", "Jarak penerbangan terisi tetapi bukan angka"),
    ("FORMAT_NUM_PCF", "Bobot penumpang (PCF) terisi tetapi bukan angka"),
    ("FORMAT_NUM_SEAT", "Jumlah kursi terisi tetapi bukan angka"),
    ("FORMAT_NUM_PAX", "Jumlah penumpang terisi tetapi bukan angka"),
    ("FORMAT_NUM_PAXNAT", "Jumlah penumpang per kebangsaan bukan angka"),
    ("WARN_PCF_ZERO", "Bobot rata-rata penumpang 0 kg atau negatif (tidak wajar)"),
    ("WARN_DIST_ZERO", "Jarak penerbangan 0 km (tidak wajar)"),
    ("WARN_PAX_OVER_SEAT", "Jumlah penumpang melebihi kapasitas kursi"),
    ("WARN_SUM_MISMATCH", "Jumlah kebangsaan tidak sama dengan total penumpang"),
    ("WARN_PAXNAT_NEG", "Jumlah penumpang per kebangsaan negatif"),
]


def _tgl(d):
    return f"{d.day:02d} {BULAN[d.month]}" if pd.notna(d) else "-"


def _baris(row, Fsub, idx):
    hits = [p for p in PRIORITY if Fsub.at[idx, p[0]]]
    problems = [p[1] for p in hits]
    d = row["FLT_DATE"]
    return {
        "title": f"{row['FLT_NUMBER']} - {_tgl(d)}",
        "flt_date": d.strftime("%Y-%m-%d") if pd.notna(d) else "",
        "detail": "; ".join(problems) if problems else "Tidak ada masalah terdeteksi",
        "airline": row["airlines_id"],
        "route": f"{row['ORI']}-{row['DEST']}",
        "lengkap": bool(Fsub.at[idx, "LENGKAP"]),
        "isi": Fsub.at[idx, "ISI"],
        "flags": [p[0] for p in hits],
        "problems": problems,
    }


def build(df, F):
    """Baris bermasalah: ada masalah kelengkapan atau masalah isi.

    Urutan tampilan deterministik: tanggal menaik, lalu id (satu-satunya kolom
    unik per baris) sebagai kunci kedua, supaya keluaran tidak bergantung pada
    urutan baris berkas data.
    """
    mask = (~F["LENGKAP"] | (F["ISI"] != "Valid")) & ~F["DUP"]
    sub = df[mask].copy()
    sub["_tgl"] = sub["FLT_DATE"]
    sub = sub.sort_values(["_tgl", "id"], kind="mergesort").drop(columns="_tgl")
    Fsub = F.loc[sub.index]

    totals = sub["airlines_id"].value_counts().to_dict()
    out = [_baris(row, Fsub, idx) for idx, row in sub.iterrows()]
    return out, {str(k): int(v) for k, v in totals.items()}


def build_valid(df, F):
    """Baris bersih total: LENGKAP dan penanda Isi "Valid", untuk tab Valid.

    Sejak penanda Isi menuntut kelengkapan, daftar ini hanya memuat rekaman
    yang benar-benar rapi; baris tidak lengkap (isi "Tidak Dinilai") tidak ikut.
    Duplikat tetap dikecualikan seperti biasa.
    """
    mask = F["LENGKAP"] & (F["ISI"] == "Valid") & ~F["DUP"]
    sub = df[mask].copy()
    sub["_tgl"] = sub["FLT_DATE"]
    sub = sub.sort_values(["_tgl", "id"], kind="mergesort").drop(columns="_tgl")
    Fsub = F.loc[sub.index]
    return [_baris(row, Fsub, idx) for idx, row in sub.iterrows()]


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
