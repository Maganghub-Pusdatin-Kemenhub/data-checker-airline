"""Kontrak normalisasi: satu tabel kerja untuk sumber berkas dan sumber API.

Yang diperiksa di sini adalah batas milik Saepul (rencana-kerja-backend.md
bagian 4 dan B2): kesamaan bentuk dua sumber, penolakan sumber yang tidak
memenuhi kontrak, dan hubungan detail kebangsaan yang tetap sejajar setelah
penyaringan atau pengurutan.
"""

import json

import pandas as pd
import pytest

from checker import rules
import ingest

EJAAN_LAMA = {
    "PASSENGER": "PASSANGER",
    "PASSENGER_SEAT": "PASSANGER_SEAT",
    "PASSENGER_DETAIL": "details",
}


# Function to read and normalize a JSON test file, because normalizer no longer owns file I/O
def _load(path):
    records = json.loads(path.read_text(encoding="utf-8"))
    return ingest.check_ready(ingest.normalize(records), origin=f"Berkas sumber {path}")


def ke_ejaan_lama(record):
    """Ubah satu record ejaan spesifikasi menjadi ejaan ekspor lama."""
    return {EJAAN_LAMA.get(k, k): v for k, v in record.items()}


def test_dua_ejaan_menghasilkan_tabel_yang_sama(make_record):
    spec = make_record()
    lama = ke_ejaan_lama(spec)

    pd.testing.assert_frame_equal(
        ingest.normalize([spec]), ingest.normalize([lama])
    )


def test_jalur_berkas_dan_jalur_api_menghasilkan_tabel_yang_sama(tmp_path, make_record):
    """Pasangan data uji yang sama: berkas ekspor lama lawan payload API."""
    spec = make_record()
    lama = ke_ejaan_lama(spec)
    path = tmp_path / "ekspor-lama.json"
    path.write_text(json.dumps([lama], ensure_ascii=False), encoding="utf-8")

    pd.testing.assert_frame_equal(
        _load(path), ingest.normalize([spec])
    )


def test_normalisasi_tidak_mengubah_record_sumber(make_record):
    lama = ke_ejaan_lama(make_record())
    asli = dict(lama)
    ingest.normalize([lama])
    assert lama == asli


@pytest.mark.parametrize("kolom", ["DISTANCE", "PASSENGER_DETAIL", "FLT_DATE"])
def test_kolom_wajib_yang_tidak_ada_ditolak(make_record, kolom):
    record = make_record()
    record.pop(kolom)
    with pytest.raises(ValueError) as galat:
        ingest.normalize([record])
    assert kolom in str(galat.value)


def test_kolom_opsional_boleh_tidak_dikirim(make_record):
    record = make_record()
    record.pop("ref_id")
    record.pop("IS_INTERNATIONAL")
    df = ingest.normalize([record])
    assert pd.isna(df.at[0, "ref_id"])
    assert pd.isna(df.at[0, "IS_INTERNATIONAL"])


def test_kolom_di_luar_kontrak_dibuang(make_record):
    df = ingest.normalize([make_record(KOLOM_TAMBAHAN="tidak dipakai")])
    assert "KOLOM_TAMBAHAN" not in df.columns


def test_sumber_bukan_daftar_ditolak():
    with pytest.raises(ValueError):
        ingest.normalize({"bukan": "daftar"})


def test_sumber_kosong_ditolak_sebelum_pemeriksaan(tmp_path):
    path = tmp_path / "kosong.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        _load(path)


def test_normalisasi_daftar_kosong_tetap_menghasilkan_kolom_kontrak():
    df = ingest.normalize([])
    assert df.empty
    assert list(df.columns) == ingest.CONTRACT_COLS + [
        c + "_N" for c in ingest.NUM_COLS
    ]


def test_sumber_tanpa_tanggal_terbaca_ditolak(tmp_path, make_record):
    path = tmp_path / "tanggal-rusak.json"
    path.write_text(
        json.dumps([
            make_record(FLT_DATE="not-a-date"),
            make_record(FLT_DATE="31/31/2026"),
        ]),
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as galat:
        _load(path)
    assert "FLT_DATE" in str(galat.value)


def test_tanggal_sebagian_rusak_tetap_nat_tanpa_tanggal_rekaan(tmp_path, make_record):
    path = tmp_path / "campur.json"
    path.write_text(
        json.dumps([
            make_record(FLT_DATE="2026-08-01"),
            make_record(FLT_DATE="not-a-date"),
        ]),
        encoding="utf-8",
    )
    df = _load(path)
    assert df.at[0, "FLT_DATE"] == pd.Timestamp("2026-08-01")
    assert pd.isna(df.at[1, "FLT_DATE"])


def test_indeks_berurutan_dan_bukan_identitas_penerbangan(make_record):
    records = [
        make_record(id="id-sama"),
        make_record(id="id-sama"),
        make_record(id="id-lain"),
    ]
    df = ingest.normalize(records)
    assert list(df.index) == [0, 1, 2]
    # Dua baris ber-id sama bukan duplikat: kunci duplikat adalah kode
    # penerbangan + tanggal + rute, bukan id maupun posisi baris.
    assert not rules.duplicate_mask(df).any()


def test_detail_kebangsaan_tetap_menempel_setelah_disaring_dan_diurutkan(make_record):
    records = [
        make_record(PASSENGER_DETAIL=[
            {"NATIONALITY": "ID", "PAX_NATIONALITY": 50},
            {"NATIONALITY": "SG", "PAX_NATIONALITY": 50},
        ]),
        make_record(PASSENGER_DETAIL=None),
        make_record(PASSENGER_DETAIL=[{"NATIONALITY": "MY", "PAX_NATIONALITY": 100}]),
    ]
    df = ingest.normalize(records)

    saring = df[df["id"] != records[1]["id"]].reset_index(drop=True)
    F, nat = rules.evaluate(saring)
    assert list(F.index) == list(saring.index)
    assert set(nat["idx"]).issubset(set(saring.index))
    assert nat.loc[nat["raw"] == "MY", "idx"].tolist() == [1]

    urut_balik = saring.iloc[::-1].reset_index(drop=True)
    F2, nat2 = rules.evaluate(urut_balik)
    assert list(F2.index) == list(urut_balik.index)
    assert nat2.loc[nat2["raw"] == "MY", "idx"].tolist() == [0]
    # Detail mengikuti barisnya, bukan posisi lama.
    assert urut_balik.at[0, "id"] == records[2]["id"]
