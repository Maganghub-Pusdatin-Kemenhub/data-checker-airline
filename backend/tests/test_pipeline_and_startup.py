from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

import config
import storage
from export import dashboard_data
from services import check_service


def test_complete_pipeline_uses_only_synthetic_source(saved_run):
    assert saved_run["kpis"] == {
        "total": 6, "base": 4, "lengkap": 3, "tidak_lengkap": 1,
        "valid": 1, "tidak_sesuai": 1, "warning": 1, "duplikat": 2,
        "pax": 240, "periode": "2026-08", "total_findings": 5,
    }
    assert saved_run["kpis"]["total"] == len(saved_run["findings"]) + len(saved_run["valid_rows"])
    assert saved_run["cap"] == config.cap_bentuk()
    assert saved_run["sumber_meta"]["file"] == "source.json"
    assert saved_run["insights"][0] == (
        "4 rekaman diperiksa: 3 lengkap, 1 tidak lengkap; "
        "isi 1 valid, 1 tidak sesuai, 1 warning."
    )
    assert any("2 baris duplikat" in line for line in saved_run["insights"])


def test_pipeline_error_before_save_keeps_previous_result(saved_run, monkeypatch):
    before = (config.RESULTS_DIR / "latest.json").read_bytes()

    def fail(_):
        raise ValueError("synthetic evaluation failure")

    monkeypatch.setattr(check_service.spec_rules, "evaluate", fail)
    with pytest.raises(ValueError, match="synthetic evaluation failure"):
        check_service.run_check()
    assert (config.RESULTS_DIR / "latest.json").read_bytes() == before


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
    assert check_service.status() == {
        "running": False, "pct": 100, "fase": "Selesai",
        "run_id": "synthetic-recovery", "error": None,
    }


def test_startup_builds_missing_result_and_snapshot(flight_file, api_module):
    api_module._build_data_on_startup()
    assert storage.load_latest()["kpis"]["total"] == 6
    assert config.SNAPSHOT_PATH.read_text(encoding="utf-8").startswith("window.DASHBOARD_DATA = ")


def test_identical_fingerprint_skips_rebuild(saved_run, api_module, monkeypatch):
    def unexpected_build(*args, **kwargs):
        raise AssertionError("Unchanged input must not rebuild")

    monkeypatch.setattr(check_service, "run_check", unexpected_build)
    api_module._build_data_on_startup()


def test_changed_source_triggers_rebuild(saved_run, flight_records, api_module):
    changed = deepcopy(flight_records)
    changed[0]["DISTANCE"] = 701
    before = config.DATA_FILE.stat()
    config.DATA_FILE.write_text(json.dumps(changed), encoding="utf-8")
    os.utime(config.DATA_FILE, ns=(before.st_atime_ns, before.st_mtime_ns))
    old_cap = saved_run["cap"]
    api_module._build_data_on_startup()
    assert storage.load_latest()["cap"] != old_cap
    assert storage.load_latest()["cap"] == config.cap_bentuk()


def test_missing_source_refuses_start_even_with_saved_results(saved_run, api_module, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_FILE", tmp_path / "missing.json")
    with pytest.raises(SystemExit, match="Berkas data tidak ditemukan"):
        api_module._build_data_on_startup()


def test_source_stamp_does_not_depend_on_file_mtime(saved_run):
    meta = dashboard_data.snapshot_meta(saved_run)
    before = config.DATA_FILE.stat()
    os.utime(config.DATA_FILE, ns=(before.st_atime_ns, before.st_mtime_ns + 5_000_000_000))
    rebuilt = check_service.run_check()
    assert meta["digenerate"].endswith("Z")
    assert meta["digenerate"] == dashboard_data.snapshot_meta(rebuilt)["digenerate"]


def test_fingerprint_detects_backend_code_changes(tmp_path, monkeypatch, flight_file):
    source = tmp_path / "backend-code"
    source.mkdir()
    code = source / "example.py"
    code.write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.setattr(config, "SRC_DIR", source)
    before = config.cap_bentuk()
    code.write_text("VALUE = 2\n", encoding="utf-8")
    assert config.cap_bentuk() != before


def test_schema_and_source_metadata_survive_result_roundtrip(saved_run):
    stored = json.loads(Path(saved_run["results_file"]).read_text(encoding="utf-8"))
    assert stored["schema"] == saved_run["schema"]
    assert stored["sumber_meta"] == saved_run["sumber_meta"]
    assert stored["cap"] == saved_run["cap"]
