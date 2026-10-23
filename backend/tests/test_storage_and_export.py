from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

import config
import storage
from export import dashboard_data


def test_latest_keeps_full_rows_and_history_keeps_samples(saved_run):
    full = storage.load_latest()
    history = json.loads(Path(saved_run["results_file"]).read_text(encoding="utf-8"))
    assert full["findings"] == saved_run["findings"]
    assert full["valid_rows"] == saved_run["valid_rows"]
    assert history["findings"] == saved_run["findings_sample"]
    assert history["valid_rows"] == saved_run["valid_sample"]
    assert full["schema"] == config.SCHEMA_VERSI
    assert Path(saved_run["results_file"]).is_relative_to(config.RESULTS_DIR)


def test_cache_reuses_parsed_result_until_file_changes(saved_run):
    first = storage.load_latest()
    assert storage.load_latest() is first
    path = config.RESULTS_DIR / "latest.json"
    before = path.stat().st_mtime_ns
    changed = deepcopy(saved_run)
    changed["run_id"] = "synthetic-replacement"
    path.write_text(json.dumps(changed), encoding="utf-8")
    os.utime(path, ns=(before + 10_000_000, before + 10_000_000))
    assert storage.load_latest()["run_id"] == "synthetic-replacement"
    assert storage.load_latest() is not first


def test_missing_results_have_no_fabricated_data():
    assert storage.load_latest() is None


def test_snapshot_uses_samples_and_preserves_true_total(saved_run):
    meta = dashboard_data.snapshot_meta(saved_run)
    snapshot = dashboard_data.build(saved_run, meta)
    assert snapshot["findings"] == saved_run["findings_sample"]
    assert snapshot["total_findings"] == 5
    assert snapshot["meta"]["digenerate"] == saved_run["sumber_stempel"]
    assert snapshot["meta"]["schema"] == config.SCHEMA_VERSI


def test_identical_snapshot_is_not_rewritten(saved_run):
    snapshot = dashboard_data.build(saved_run, dashboard_data.snapshot_meta(saved_run))
    path = dashboard_data.write_snapshot(snapshot, config.SNAPSHOT_PATH)
    sentinel = 1_700_000_000_000_000_000
    os.utime(path, ns=(sentinel, sentinel))
    before = path.stat().st_mtime_ns
    before_bytes = path.read_bytes()
    dashboard_data.write_snapshot(snapshot, path)
    assert path.stat().st_mtime_ns == before
    assert path.read_bytes() == before_bytes
    assert b"\r\n" not in before_bytes


def test_changed_snapshot_is_written_and_is_valid_json(saved_run):
    snapshot = dashboard_data.build(saved_run, dashboard_data.snapshot_meta(saved_run))
    dashboard_data.write_snapshot(snapshot, config.SNAPSHOT_PATH)
    snapshot["meta"]["sumber"] = "simulasi untuk uji"
    dashboard_data.write_snapshot(snapshot, config.SNAPSHOT_PATH)
    text = config.SNAPSHOT_PATH.read_text(encoding="utf-8")
    decoded = json.loads(text.removeprefix("window.DASHBOARD_DATA = ").removesuffix(";\n"))
    assert decoded["meta"]["sumber"] == "simulasi untuk uji"


@pytest.mark.regression
@pytest.mark.parametrize("failure", ["temporary_write", "replace"])
def test_interrupted_publication_preserves_previous_complete_result(saved_run, monkeypatch, failure):
    path = config.RESULTS_DIR / "latest.json"
    previous = path.read_bytes()
    if failure == "temporary_write":
        original_temp = storage.tempfile.NamedTemporaryFile

        class InterruptedWriter:
            def __init__(self, *args, **kwargs):
                self.file = original_temp(*args, **kwargs)
                self.name = self.file.name

            def __enter__(self):
                self.file.__enter__()
                return self

            def __exit__(self, *args):
                return self.file.__exit__(*args)

            def write(self, data):
                self.file.write(data[:20])
                raise OSError("synthetic interrupted temporary write")

        def choose_writer(*args, **kwargs):
            if kwargs.get("prefix", "").startswith(".latest.json."):
                return InterruptedWriter(*args, **kwargs)
            return original_temp(*args, **kwargs)

        monkeypatch.setattr(storage.tempfile, "NamedTemporaryFile", choose_writer)
        expected_error = "interrupted temporary write"
    else:
        original_replace = storage.os.replace

        def interrupted_replace(source, destination):
            if Path(destination) == path:
                raise OSError("synthetic interrupted atomic replace")
            return original_replace(source, destination)

        monkeypatch.setattr(storage.os, "replace", interrupted_replace)
        expected_error = "interrupted atomic replace"

    replacement = deepcopy(saved_run)
    replacement["run_id"] = "synthetic-interrupted-run"
    with pytest.raises(OSError, match=expected_error):
        storage.save_result(replacement)
    assert path.read_bytes() == previous, "Publishing must not truncate the previous public result"
    assert not list(config.RESULTS_DIR.glob(".latest.json.*.tmp"))
