from etl_trace import action

import pandas as pd

from domain.labels import KEY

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

# Field blok teknis, urut pedoman bagian 3.2, ditampilkan apa adanya.
FIELD_TEKNIS = ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST", "AIRCRAFT_HOUR",
                "DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]

# Nilai ringkas untuk membandingkan kiriman ganda di panel.
FIELD_DUP = ["PASSENGER", "PASSENGER_SEAT", "PCF", "AIRCRAFT_HOUR", "DISTANCE"]


def _tgl(d):
    return f"{d.day:02d} {BULAN[d.month]}" if pd.notna(d) else "-"


def _tgl_iso(d):
    return d.strftime("%Y-%m-%d") if pd.notna(d) else ""


def _teks(v):
    """Nilai apa adanya sebagai teks; kosong menjadi "" dan bilangan bulat
    ditulis tanpa desimal supaya keluarannya stabil."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        return str(v).strip()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _kirim_wib(ref_id):
    """ref_id (Unix ms) menjadi waktu WIB dengan offset +7 tetap, supaya
    keluarannya tidak bergantung zona waktu mesin."""
    if ref_id is None:
        return ""
    try:
        ms = pd.to_numeric(ref_id, errors="coerce")
        if pd.isna(ms):
            return ""
        d = pd.Timestamp(int(ms), unit="ms", tz="UTC") + pd.Timedelta(hours=7)
        return f"{d.day:02d} {BULAN[d.month]} {d.year} {d.hour:02d}:{d.minute:02d} WIB"
    except (TypeError, ValueError, OverflowError):
        return ""


@action("domain.findings._peta_nat")
def _peta_nat(nat):
    """idx baris -> entri rincian kebangsaan apa adanya, daftar kode bukan
    ISO2, dan jumlah angka yang terurai. Dihitung sekali per build."""
    peta = {}
    if nat is None or len(nat) == 0:
        return peta
    for t in nat.itertuples(index=False):
        rek = peta.setdefault(t.idx, {"entries": [], "bad": [], "sum": 0.0, "ada": False})
        kode = str(t.raw) if t.raw is not None else ""
        rek["entries"].append([kode, str(t.pax_raw) if t.pax_raw is not None else ""])
        if not bool(t.spec_ok):
            rek["bad"].append(kode)
        if pd.notna(t.pax):
            rek["sum"] += float(t.pax)
            rek["ada"] = True
    for rek in peta.values():
        s = rek.pop("sum")
        ada = rek.pop("ada")
        rek["total"] = None if not ada else (int(s) if float(s).is_integer() else round(float(s), 2))
    return peta


@action("domain.findings._peta_dup")
def _peta_dup(df, F):
    """idx baris ganda -> jumlah kiriman dan daftar kiriman urut id, untuk
    dibandingkan di blok teknis panel."""
    peta = {}
    if "DUP" not in F or not F["DUP"].any():
        return peta
    sub = df[F["DUP"].to_numpy()]
    for _, grup in sub.groupby(KEY, sort=False):
        anggota = []
        for _, r in grup.sort_values("id").iterrows():
            anggota.append({
                "id": _teks(r.get("id")),
                "kirim": _kirim_wib(r.get("ref_id")),
                **{c: _teks(r.get(c)) for c in FIELD_DUP},
            })
        for i in grup.index:
            peta[i] = {"jumlah": len(anggota), "anggota": anggota}
    return peta


def _baris(row, Fsub, idx, nat_peta, dup_peta, dengan_teknis=True):
    hits = [p for p in PRIORITY if Fsub.at[idx, p[0]]]
    problems = [p[1] for p in hits]
    d = row["FLT_DATE"]
    nrek = nat_peta.get(idx)
    dup = dup_peta.get(idx)
    if problems:
        detail = "; ".join(problems)
    elif dup:
        detail = f"Tercatat ganda untuk kode penerbangan dan tanggal yang sama ({dup['jumlah']} kiriman)."
    else:
        detail = "Tidak ada masalah terdeteksi"
    out = {
        "title": f"{row['FLT_NUMBER']} - {_tgl(d)}",
        "flt_date": _tgl_iso(d),
        "detail": detail,
        "airline": row["airlines_id"],
        "route": f"{row['ORI']}-{row['DEST']}",
        "lengkap": bool(Fsub.at[idx, "LENGKAP"]),
        "isi": Fsub.at[idx, "ISI"],
        "flags": [p[0] for p in hits],
        "problems": problems,
    }
    if dengan_teknis:
        out["teknis"] = {
            "id": _teks(row.get("id")),
            "kirim": _kirim_wib(row.get("ref_id")),
            "nilai": {c: (_tgl_iso(d) if c == "FLT_DATE" else _teks(row.get(c)))
                      for c in FIELD_TEKNIS},
            "nat": nrek["entries"] if nrek else [],
            "nat_bad": nrek["bad"] if nrek else [],
            "nat_total": nrek["total"] if nrek else None,
        }
    if dup:
        out["dup"] = dup
    return out


@action("domain.findings.build")
def build(df, F, nat=None):
    """Baris bermasalah ATAU tercatat ganda, dengan blok teknis.

    Sejak putaran rincian teknis, baris duplikat ikut masuk daftar supaya
    panelnya bisa dibuka; rincian kiriman gandanya ada di blok teknis, bukan
    sebagai kolom tabel. Urutan tampilan deterministik: tanggal menaik, lalu id
    (satu-satunya kolom unik per baris) sebagai kunci kedua, supaya keluaran
    tidak bergantung pada urutan baris berkas data.
    """
    mask = (~F["LENGKAP"]) | (F["ISI"] != "Valid") | F["DUP"]
    sub = df[mask].copy()
    sub["_tgl"] = sub["FLT_DATE"]
    sub = sub.sort_values(["_tgl", "id"], kind="mergesort").drop(columns="_tgl")
    Fsub = F.loc[sub.index]

    nat_peta = _peta_nat(nat)
    dup_peta = _peta_dup(df, F)
    totals = sub["airlines_id"].value_counts().to_dict()
    out = [_baris(row, Fsub, idx, nat_peta, dup_peta) for idx, row in sub.iterrows()]
    return out, {str(k): int(v) for k, v in totals.items()}


@action("domain.findings.build_valid")
def build_valid(df, F, nat=None):
    """Baris bersih total: LENGKAP dan penanda Isi "Valid", untuk tab Valid.

    Sejak penanda Isi menuntut kelengkapan, daftar ini hanya memuat rekaman
    yang benar-benar rapi; baris tidak lengkap (isi "Tidak Dinilai") tidak ikut.
    Duplikat tetap dikecualikan seperti biasa. Blok teknis sengaja tidak ikut:
    langkah ramping ukuran hasil memprioritaskan blok teknis pada baris
    bermasalah dan baris ganda.
    """
    mask = F["LENGKAP"] & (F["ISI"] == "Valid") & ~F["DUP"]
    sub = df[mask].copy()
    sub["_tgl"] = sub["FLT_DATE"]
    sub = sub.sort_values(["_tgl", "id"], kind="mergesort").drop(columns="_tgl")
    Fsub = F.loc[sub.index]
    return [_baris(row, Fsub, idx, {}, {}, dengan_teknis=False)
            for idx, row in sub.iterrows()]


@action("domain.findings.sample")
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
