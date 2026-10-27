"""Portable boundary checks; actual InnoDB behavior is tested separately."""

import argparse
from datetime import date
import hashlib
import json
from unittest.mock import Mock

import pandas as pd
import pytest

from db import write
from pipeline import reports, rows
import worker


def test_payload_identity_duplicate_evidence_and_summary(flight_records, make_frame):
    frame = make_frame(flight_records)
    frame.index = [11, 24, 38, 52, 76, 99]
    frame["id"] = "same-source-id"  # Identity must never depend on source IDs.
    checked = rows.build(frame)
    report = reports.build(checked)
    flights, nationalities, flags, summaries = write.payloads(checked, report, "run")
    assert len(flights) == 6
    assert [r[1] for r in flights] == [1, 2, 3, 4, 5, 6]
    for saved, (idx, source) in zip(flights, checked.frame.iterrows()):
        result = json.loads(saved[-1])
        assert result["title"].startswith(str(source["FLT_NUMBER"]))
        assert result["isi"] == checked.flags.at[idx, "ISI"]
        assert result["lengkap"] == bool(checked.flags.at[idx, "LENGKAP"])
        assert json.loads(saved[-2])["id"] == "same-source-id"
    expected_flags = sum(int(v) for k in checked.flags if k.startswith(("MISS_", "FORMAT_", "WARN_"))
                         for v in checked.flags[k])
    assert len(flags) == expected_flags
    positions = dict(zip(frame.index, range(1, 7)))
    assert [r[1] for r in nationalities] == [positions[i] for i in checked.nationalities["idx"]]
    duplicates = [r for r in flights if r[11]]
    assert len(duplicates) == 2 and duplicates[0][13] == duplicates[1][13]
    first = checked.frame.iloc[duplicates[0][1] - 1]
    expected_key = [first["FLT_NUMBER"], first["FLT_DATE"].strftime("%Y-%m-%d"), first["ORI"], first["DEST"]]
    assert duplicates[0][13] == hashlib.sha256(write.as_json(expected_key).encode()).hexdigest()
    global_report = json.loads(summaries[0][-1])
    assert global_report["metrics"] == report["metrics"]
    assert global_report["kpis"] == report["kpis"]
    assert len(summaries) == 1 + sum(len(report[k]) for k in ("scorecard", "daily", "daily_by_airline"))
    assert json.loads(write.as_json({"empty": float("nan"), "date": pd.NaT})) == {"empty": None, "date": None}
    with pytest.raises(ValueError, match="rincian"):
        write.payloads(checked, {**report, "findings": []}, "run")


def test_month_validation_preserves_unreadable_rows(make_frame, make_record):
    frame = make_frame([make_record(), make_record(FLT_DATE="bad")])
    write.validate_month(frame, date(2026, 8, 1))
    checked = rows.build(frame)
    report = reports.build(checked)
    saved, _, _, _ = write.payloads(checked, report, "run")
    assert len(saved) == 2 and saved[1][6] is None
    assert "MISS_FLT_DATE" in json.loads(saved[1][-1])["flags"]
    assert all(day["tanggal"] != "NaT" for day in report["daily_by_airline"])
    with pytest.raises(ValueError, match="kosong"):
        write.validate_month(frame.iloc[:0], date(2026, 8, 1))
    with pytest.raises(ValueError, match="luar bulan"):
        write.validate_month(frame, date(2026, 9, 1))
    with pytest.raises(ValueError, match="Tidak ada tanggal"):
        write.validate_month(frame.iloc[1:], date(2026, 8, 1))
    assert worker.parse_month("2026-08") == date(2026, 8, 1)
    for invalid in ("2026-8", "2026-13", "2026-08-01"):
        with pytest.raises(argparse.ArgumentTypeError):
            worker.parse_month(invalid)


def test_worker_busy_does_not_load_or_create_run(monkeypatch):
    conn, load = Mock(), Mock()
    monkeypatch.setattr(write, "execute", lambda c, sql, params=(): [("db",)] if "DATABASE()" in sql else [(0,)])
    with pytest.raises(write.WorkerBusy):
        worker.run(date(2026, 8, 1), load, connect=lambda: conn)
    load.assert_not_called()
    conn.commit.assert_not_called()
    conn.close.assert_called_once()


def test_worker_failure_records_failure_without_exposing_source_message(monkeypatch, capsys, make_frame):
    from contextlib import nullcontext

    conn = Mock()
    monkeypatch.setattr(write, "worker_lock", lambda c: nullcontext())
    monkeypatch.setattr(write, "recover_interrupted", Mock())
    monkeypatch.setattr(write, "start_run", lambda *a: "attempt")
    monkeypatch.setattr(write, "progress", Mock())
    fail = Mock()
    monkeypatch.setattr(write, "fail_run", fail)
    publish = Mock()
    monkeypatch.setattr(write, "publish", publish)
    def broken_source():
        raise ValueError("secret-in-source-response")
    with pytest.raises(ValueError):
        worker.run(date(2026, 8, 1), broken_source, connect=lambda: conn)
    fail.assert_called_once_with(conn, "attempt", "ValueError")
    publish.assert_not_called()
    conn.close.assert_called_once()
    assert capsys.readouterr().err == "Started run: attempt\n"

    # Keep the attempt UUID available on CLI failure, including publication.
    original_run = worker.run
    for stage, error in (("source", ValueError("secret-in-source-response")),
                         ("publication", ConnectionError("secret-in-commit-response"))):
        conn.reset_mock()
        fail.reset_mock()
        publish.reset_mock()
        publish.side_effect = error if stage == "publication" else None
        def load():
            if stage == "source":
                raise error
            return make_frame()
        def isolated_run(month, load_frame, **kwargs):
            return original_run(month, load, connect=lambda: conn)
        monkeypatch.setattr(worker, "run", isolated_run)
        assert worker.main(["--month", "2026-08", "--file", "synthetic.json"]) == 1
        output = capsys.readouterr()
        assert output.err.startswith("Started run: attempt\n")
        assert f"Worker gagal ({type(error).__name__})" in output.err
        assert "secret-in-" not in output.err
        assert "Published run:" not in output.out
        fail.assert_called_once()
        assert fail.call_args.args[0].conn is conn
        assert fail.call_args.args[1:] == ("attempt", type(error).__name__)
        conn.close.assert_called_once()


def test_publication_rollback_before_switch_on_child_write_failure(monkeypatch, flight_records, make_frame):
    conn = Mock()
    checked = rows.build(make_frame(flight_records))
    calls = []
    monkeypatch.setattr(write, "assert_lock", lambda c: None)
    def sql(c, query, params=(), many=False):
        calls.append(query)
        if "FOR UPDATE" in query:
            return [("running", date(2026, 8, 1))]
        if "INSERT INTO flags" in query:
            raise RuntimeError("injected child write failure")
        return []
    monkeypatch.setattr(write, "execute", sql)
    with pytest.raises(RuntimeError, match="injected"):
        write.publish(conn, "attempt", checked, reports.build(checked))
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    assert not any("superseded" in query for query in calls)
