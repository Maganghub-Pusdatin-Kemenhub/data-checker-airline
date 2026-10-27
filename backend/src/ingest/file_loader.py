"""Normalisasi sumber menjadi satu tabel kerja untuk pemeriksaan.

Dua sumber, yaitu ekspor JSON dan respons API HUBNET, harus menghasilkan tabel
kerja yang sama bentuknya. Karena itu seluruh normalisasi berada di
`normalize()`, dan `load()` hanya menambahkan pembacaan berkas.

Kontrak keluaran (rencana-kerja-backend.md bagian 4):

- ejaan mengikuti spesifikasi: `PASSENGER`, `PASSENGER_SEAT`, `PASSENGER_DETAIL`;
- ejaan ekspor lama (`PASSANGER`, `PASSANGER_SEAT`, `details`) dipetakan di sini,
  nilai kiriman tidak diubah;
- `FLT_DATE` diurai untuk pemeriksaan; yang tidak terbaca menjadi NaT dan tidak
  diganti dengan tanggal rekaan;
- kolom `_N` berisi hasil konversi angka, nilai asli tidak ditimpa;
- indeks berurutan 0..n-1 dan bukan identitas penerbangan;
- nilai kosong atau bukan angka tidak diisi dengan nilai yang membuatnya lolos.

Keputusan yang menyertai kontrak ini:

- kolom wajib yang tidak ada sama sekali ditolak (`SumberError`), bukan diisi
  kosong. Kolom hilang adalah pelanggaran kontrak sumber, bukan data buruk;
- sumber tanpa baris, atau tanpa satu pun `FLT_DATE` yang dapat diurai, ditolak
  (`SumberKosong`) sebelum pemeriksaan dimulai, sehingga pemeriksaan tidak
  berjalan di atas tabel yang tidak bisa diperiksa;
- `PASSENGER_DETAIL` diterima sebagai daftar atau null. Bentuk lain, misalnya
  string JSON, belum terbukti datang dari HUBNET; nilainya dibiarkan apa adanya
  dan aturan domain akan membacanya sebagai "detail tidak dikirim".
"""

from etl_trace import action, span

import json

import pandas as pd

RENAME = {
    "PASSANGER": "PASSENGER",
    "PASSANGER_SEAT": "PASSENGER_SEAT",
    "details": "PASSENGER_DETAIL",
}

NUM_COLS = ["DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]

# Kolom yang harus ada pada sumber. `IS_INTERNATIONAL` dan `ref_id` opsional
# menurut pedoman atau hanya dipakai untuk keterangan, jadi boleh tidak dikirim.
WAJIB = [
    "id", "airlines_id", "FLT_NUMBER", "FLT_DATE", "ORI", "DEST",
    "DISTANCE", "AIRCRAFT_HOUR", "PCF", "PASSENGER_SEAT", "PASSENGER",
    "PASSENGER_DETAIL",
]
OPSIONAL = ["ref_id", "IS_INTERNATIONAL"]

KOLOM = [
    "id", "ref_id", "airlines_id", "FLT_NUMBER", "FLT_DATE", "ORI", "DEST",
    "DISTANCE", "AIRCRAFT_HOUR", "PCF", "IS_INTERNATIONAL", "PASSENGER_SEAT",
    "PASSENGER", "PASSENGER_DETAIL",
]


class SumberError(Exception):
    """Sumber tidak memenuhi kontrak sehingga tidak boleh diperiksa."""


class SumberKosong(SumberError):
    """Sumber terbaca, tetapi tidak berisi data yang dapat diperiksa."""


def _kerangka_kosong():
    """Tabel kosong dengan kolom dan tipe yang sama seperti hasil normalisasi."""
    df = pd.DataFrame({c: pd.Series(dtype="object") for c in KOLOM})
    df["FLT_DATE"] = pd.Series(dtype="datetime64[ns]")
    for c in NUM_COLS:
        df[c + "_N"] = pd.Series(dtype="float64")
    return df[KOLOM + [c + "_N" for c in NUM_COLS]]


@action("ingest.file_loader.normalize")
def normalize(records):
    """Ubah daftar record dari sumber mana pun menjadi tabel kerja.

    Fungsi murni: tidak membaca berkas, tidak menulis apa pun, dan tidak
    memutuskan apakah sumber layak diperiksa. Keputusan itu ada di
    `periksa_siap_diperiksa()`.
    """
    with span("ingest.file_loader.normalize.check_records_is_none"):
        if records is None:
            return _kerangka_kosong()
    with span("ingest.file_loader.normalize.check_not_isinstance_records_list_tuple"):
        if not isinstance(records, (list, tuple)):
            raise SumberError(
                f"Sumber harus berupa daftar record, bukan {type(records).__name__}."
            )
    with span("ingest.file_loader.normalize.check_len_records_0"):
        if len(records) == 0:
            return _kerangka_kosong()
    with span("ingest.file_loader.normalize.check_not_all_isinstance_r_dict_for_r_in_records"):
        if not all(isinstance(r, dict) for r in records):
            raise SumberError("Setiap record sumber harus berupa objek.")

    with span("ingest.file_loader.normalize.df"):
        df = pd.DataFrame(list(records)).rename(columns=RENAME)

    with span("ingest.file_loader.normalize.kembar"):
        kembar = df.columns[df.columns.duplicated()].tolist()
    with span("ingest.file_loader.normalize.check_kembar"):
        if kembar:
            raise SumberError(
                "Sumber memuat kolom ganda setelah pemetaan ejaan: " + ", ".join(kembar)
            )

    with span("ingest.file_loader.normalize.hilang"):
        hilang = [c for c in WAJIB if c not in df.columns]
    with span("ingest.file_loader.normalize.check_hilang"):
        if hilang:
            raise SumberError(
                "Kolom wajib tidak ada pada sumber: " + ", ".join(hilang)
            )

    with span("ingest.file_loader.normalize.loop_c"):
        for c in OPSIONAL:
            if c not in df.columns:
                df[c] = None

    # Hanya kolom kontrak yang dibawa; kolom lain tidak dipakai pemeriksaan dan
    # dibuang supaya dua sumber menghasilkan bentuk yang identik.
    with span("ingest.file_loader.normalize.df_11"):
        df = df[KOLOM].reset_index(drop=True)
    # format="mixed": tiap nilai diurai sendiri, tanpa menebak satu format untuk
    # seluruh kolom. Nilai yang tidak terbaca menjadi NaT.
    with span("ingest.file_loader.normalize.df_flt_date"):
        df["FLT_DATE"] = pd.to_datetime(df["FLT_DATE"], errors="coerce", format="mixed")
    with span("ingest.file_loader.normalize.loop_c_13"):
        for c in NUM_COLS:
            with span("normalize.numeric." + c, count=len(df)):
                df[c + "_N"] = pd.to_numeric(df[c], errors="coerce")
    return df[KOLOM + [c + "_N" for c in NUM_COLS]]


@action("ingest.file_loader.periksa_siap_diperiksa")
def periksa_siap_diperiksa(df, asal="sumber"):
    """Tolak tabel yang tidak mungkin diperiksa, dengan alasan yang jelas.

    Dipakai jalur berkas dan jalur API supaya keduanya menolak keadaan yang sama.
    Pemeriksaan tidak dijalankan di atas tabel kosong atau tabel tanpa tanggal
    terbaca: keduanya hanya akan gagal lebih dalam dengan pesan yang kabur.
    """
    with span("ingest.file_loader.periksa_siap_diperiksa.check_df_empty"):
        if df.empty:
            raise SumberKosong(f"{asal} tidak berisi record.")
    with span("ingest.file_loader.periksa_siap_diperiksa.check_not_df_flt_date_notna_any"):
        if not df["FLT_DATE"].notna().any():
            raise SumberKosong(f"{asal} tidak memuat satu pun FLT_DATE yang dapat diurai.")
    return df


@action("ingest.file_loader.load")
def load(path):
    """Baca ekspor JSON lalu normalkan. Berkas sumber tidak pernah diubah."""
    with span("ingest.file_loader.load.with_open"):
        with open(path, encoding="utf-8") as berkas:
            isi = json.load(berkas)
    with span("ingest.file_loader.load.df"):
        df = normalize(isi)
    return periksa_siap_diperiksa(df, asal=f"Berkas sumber {path}")
