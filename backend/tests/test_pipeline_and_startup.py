from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os

import pandas as pd
import pytest

import config
import storage
from export import dashboard_data
from ingest import file_loader
from pipeline import reports, rows
from services import check_service


@pytest.fixture(autouse=True)
def reset_run_status():
    check_service.end_run()
    yield
    check_service.end_run()


def test_complete_pipeline_uses_only_synthetic_source(saved_run, flight_file, monkeypatch):
    expected = {
        "total": 6, "base": 4, "lengkap": 3, "tidak_lengkap": 1,
        "valid": 1, "tidak_sesuai": 1, "warning": 1, "duplikat": 2,
        "pax": 240, "periode": "2026-08", "total_findings": 5,
    }
    assert all(saved_run["kpis"][key] == value for key, value in expected.items())
    assert saved_run["kpis"]["total"] == len(saved_run["findings"]) + len(saved_run["valid_rows"])
    assert saved_run["insights"]
    assert all(isinstance(line, str) and line.strip() for line in saved_run["insights"])

    # Exercise the future worker's calculation stages without any publication.
    frame = file_loader.load(flight_file)
    frame = frame.drop(columns=[c for c in frame if c.endswith("_N")])
    frame.index = [11, 24, 38, 52, 76, 99]
    before = frame.copy(deep=True)
    state = check_service.status()

    def unexpected_io(*args, **kwargs):
        raise AssertionError("Calculation stages must not load, fingerprint, or save")

    monkeypatch.setattr(storage, "save_result", unexpected_io)
    monkeypatch.setattr(file_loader, "load", unexpected_io)
    monkeypatch.setattr(config, "cap_bentuk", unexpected_io)
    checked = rows.build(frame)
    report = reports.build(checked)
    assert report == reports.build(checked)
    for key, value in report.items():
        assert value == saved_run[key], key
    pd.testing.assert_frame_equal(frame, before)
    assert checked.flags.index.equals(frame.index)
    assert set(checked.nationalities["idx"]) == set(frame.index)
    assert check_service.status() == state
    repeated_index = frame.copy()
    repeated_index.index = [11] * len(repeated_index)
    with pytest.raises(ValueError, match="Indeks"):
        rows.build(repeated_index)


def test_pipeline_error_before_save_keeps_previous_result(saved_run, monkeypatch):
    before = deepcopy(storage.load_latest())

    def fail(_):
        raise ValueError("synthetic evaluation failure")

    monkeypatch.setattr(rows.spec_rules, "evaluate", fail)
    with pytest.raises(ValueError):
        check_service.run_check()
    published = storage.load_latest()
    for key in ("run_id", "kpis", "metrics"):
        assert published[key] == before[key]


def test_only_one_thread_can_acquire_a_run():
    with ThreadPoolExecutor(max_workers=8) as executor:
        accepted = list(executor.map(lambda _: check_service.begin_run(), range(24)))
    assert accepted.count(True) == 1
    assert check_service.status()["running"] is True
    check_service.end_run(run_id="synthetic-finished")
    assert check_service.begin_run() is True


def test_status_returns_a_copy_and_success_resets_error():
    check_service.begin_run()
    state = check_service.status()
    state["running"] = False
    assert check_service.status()["running"] is True
    check_service.end_run(error="synthetic failure")
    assert check_service.status()["error"] == "synthetic failure"
    check_service.begin_run()
    check_service.end_run(run_id="synthetic-recovery")
    recovered = check_service.status()
    assert recovered["running"] is False
    assert recovered["run_id"] == "synthetic-recovery"
    assert recovered["error"] is None


def test_explicit_run_publishes_a_report_for_readers(flight_file):
    result = check_service.run_check(data_path=flight_file)
    assert storage.load_latest()["kpis"] == result["kpis"]
    assert storage.load_latest()["metrics"] == result["metrics"]
    assert len(storage.load_latest()["findings"]) == 5


def test_reading_reports_does_not_start_a_new_run(saved_run, monkeypatch):
    def unexpected_build(*args, **kwargs):
        raise AssertionError("Reading a published report must not run the checker")

    monkeypatch.setattr(check_service, "run_check", unexpected_build)
    assert storage.load_latest()["kpis"] == saved_run["kpis"]
    assert storage.load_latest()["metrics"] == saved_run["metrics"]


def test_explicit_run_uses_changed_source(saved_run, flight_records):
    changed = deepcopy(flight_records)
    changed[0]["DISTANCE"] = 0
    config.DATA_FILE.write_text(json.dumps(changed), encoding="utf-8")
    updated = check_service.run_check(data_path=config.DATA_FILE)
    assert updated["kpis"]["total"] == saved_run["kpis"]["total"]
    assert updated["kpis"]["warning"] == saved_run["kpis"]["warning"] + 1
    assert storage.load_latest()["kpis"] == updated["kpis"]


def test_missing_source_keeps_previous_published_result(saved_run, tmp_path):
    before = deepcopy(storage.load_latest())
    with pytest.raises((OSError, ValueError)):
        check_service.run_check(data_path=tmp_path / "missing.json")
    published = storage.load_latest()
    for key in ("run_id", "kpis", "metrics"):
        assert published[key] == before[key]
    assert storage.load_latest()["kpis"] == saved_run["kpis"]


def test_source_stamp_does_not_depend_on_file_mtime(saved_run):
    meta = dashboard_data.snapshot_meta(saved_run)
    before = config.DATA_FILE.stat()
    os.utime(config.DATA_FILE, ns=(before.st_atime_ns, before.st_mtime_ns + 5_000_000_000))
    rebuilt = check_service.run_check()
    assert meta["digenerate"].endswith("Z")
    assert meta["digenerate"] == dashboard_data.snapshot_meta(rebuilt)["digenerate"]


def test_read_service_sees_newly_published_result(saved_run):
    replacement = deepcopy(saved_run)
    replacement["run_id"] = "synthetic-new-publication"
    replacement["metrics"]["skor"] = 12.3
    storage.save_result(replacement)
    assert storage.load_latest()["metrics"]["skor"] == 12.3


def test_public_report_fields_survive_result_roundtrip(saved_run):
    stored = storage.load_latest()
    for key in ("run_id", "kpis", "metrics"):
        assert stored[key] == saved_run[key]
