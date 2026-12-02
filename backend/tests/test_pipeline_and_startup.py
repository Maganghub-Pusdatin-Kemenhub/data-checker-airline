import json
import os

import pandas as pd
import pytest

import config
from ingest import normalizer
from checker import reports, rows


# Function to read and normalize a JSON test file, because normalizer no longer owns file I/O
def _load(path):
    records = json.loads(path.read_text(encoding="utf-8"))
    return normalizer.check_ready(normalizer.normalize(records))


def test_complete_pipeline_uses_only_synthetic_source(flight_file):
    expected = {
        "total": 6, "base": 4, "lengkap": 3, "tidak_lengkap": 1,
        "valid": 1, "tidak_sesuai": 1, "warning": 1, "duplikat": 2,
        "pax": 240, "periode": "2026-08", "total_findings": 5,
    }
    frame = _load(flight_file)
    base_report = reports.build(rows.build(frame))
    assert all(base_report["kpis"][key] == value for key, value in expected.items())
    assert base_report["kpis"]["total"] == len(base_report["display_rows"])

    frame = frame.drop(columns=[c for c in frame if c.endswith("_N")])
    frame.index = [11, 24, 38, 52, 76, 99]
    before = frame.copy(deep=True)

    checked = rows.build(frame)
    report = reports.build(checked)
    assert report == reports.build(checked)
    assert report == base_report
    pd.testing.assert_frame_equal(frame, before)
    assert checked.flags.index.equals(frame.index)
    assert set(checked.nationalities["idx"]) == set(frame.index)

    repeated_index = frame.copy()
    repeated_index.index = [11] * len(repeated_index)
    with pytest.raises(ValueError, match="Indeks"):
        rows.build(repeated_index)


def test_source_stamp_does_not_depend_on_file_mtime(flight_file):
    first = reports.build(rows.build(_load(flight_file)))
    before = config.DATA_FILE.stat()
    os.utime(config.DATA_FILE, ns=(before.st_atime_ns, before.st_mtime_ns + 5_000_000_000))
    rebuilt = reports.build(rows.build(_load(flight_file)))
    assert first["sumber_stempel"].endswith("Z")
    assert first["sumber_stempel"] == rebuilt["sumber_stempel"]
