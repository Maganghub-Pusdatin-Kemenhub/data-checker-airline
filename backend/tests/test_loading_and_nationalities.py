import json

import pandas as pd
import pytest

from checker.nationalities import map_nationality
from ingest import file_loader


def test_legacy_export_names_are_normalized_without_rewriting_source(tmp_path, make_record):
    row = make_record()
    for old, new in file_loader.FIELD_ALIASES.items():
        row[old] = row.pop(new)
    path = tmp_path / "legacy.json"
    original = json.dumps([row], ensure_ascii=False).encode("utf-8")
    path.write_bytes(original)
    df = file_loader.load(path)
    assert path.read_bytes() == original
    assert set(file_loader.FIELD_ALIASES.values()).issubset(df.columns)
    assert not set(file_loader.FIELD_ALIASES).intersection(df.columns)
    assert df.at[0, "PASSENGER_DETAIL"] == row["details"]


def test_numeric_conversion_preserves_raw_input(tmp_path, make_record):
    row = make_record(DISTANCE="not-a-number", PCF="100", PASSENGER="100")
    path = tmp_path / "raw.json"
    path.write_text(json.dumps([row]), encoding="utf-8")
    df = file_loader.load(path)
    assert df.at[0, "DISTANCE"] == "not-a-number"
    assert pd.isna(df.at[0, "DISTANCE_N"])
    assert df.at[0, "PCF"] == "100"
    assert df.at[0, "PCF_N"] == 100


def test_unreadable_date_does_not_become_an_invented_date(tmp_path, make_record):
    # Normalisasi tidak pernah mengarang tanggal: nilai yang tidak terbaca NaT.
    df = file_loader.normalize([make_record(FLT_DATE="not-a-date")])
    assert pd.isna(df.at[0, "FLT_DATE"])

    # Jalur berkas menolak sumber yang tidak punya satu pun tanggal terbaca,
    # dengan pesan yang jelas, sebelum pemeriksaan dijalankan.
    path = tmp_path / "bad-date.json"
    path.write_text(json.dumps([make_record(FLT_DATE="not-a-date")]), encoding="utf-8")
    with pytest.raises(file_loader.EmptySourceError):
        file_loader.load(path)


@pytest.mark.parametrize(("raw", "expected"), [
    ("ID", "ID"), (" id ", "ID"), ("IDN", "ID"), ("Indonesia", "ID"),
    ("Singapore", "SG"), ("HONG KONG (CHINA)", "HK"),
    ("TIMOR-LESTE, DEMOCRATIC REPUBLIC OF", "TL"),
    ("FRANCE, FRENCH REPUBLIC", "FR"),
    ("", None), (None, None), ("NaN", None), ("ZZ", None), (123, None),
])
def test_country_mapping_preserves_documented_corrections(raw, expected):
    assert map_nationality(raw) == expected
