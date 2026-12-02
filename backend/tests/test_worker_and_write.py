"""Portable boundary checks; actual InnoDB behavior is tested separately."""

import argparse
import hashlib
import json
from datetime import date
from unittest.mock import Mock

import pandas as pd
import pytest
import worker
from store import write
from store.errors import RunOutcome, RunStatus
from checker import reports, rows


def _reference_payloads_before_positional_alignment(checked, report, run_id):
    """Baseline row assembly used to prove the optimized tuples stay identical."""
    frame, flags = checked.frame, checked.flags
    is_finding = flags["IS_FINDING"]
    if len(report["display_rows"]) != len(frame):
        raise ValueError("reference display length mismatch")
    display = dict(zip(frame.index, report["display_rows"]))
    flights = []
    for idx, row in frame.iterrows():
        f = flags.loc[idx]
        duplicate = bool(f["DUP"])
        duplicate_key = [row[k].date() if k == "FLT_DATE" and pd.notna(row[k]) else row[k]
                         for k in write.KEY]
        group = hashlib.sha256(write.as_json(duplicate_key).encode()).hexdigest() if duplicate else None
        flights.append((run_id, frame.index.get_loc(idx) + 1, write.text(row.get("id")), write.text(row.get("ref_id")),
            write.text(row.get("airlines_id")), write.text(row.get("FLT_NUMBER")),
            None if pd.isna(row["FLT_DATE"]) else row["FLT_DATE"].date(),
            write.text(row.get("ORI")), write.text(row.get("DEST")), bool(f["LENGKAP"]),
            f["ISI"], duplicate, bool(is_finding.at[idx]), group, write.as_json(display[idx])))
    summaries = [(run_id, "global", "global", None, None, write.as_json({
        k: report[k] for k in ("kpis", "metrics", "findings_total_by_airline")}))]
    for key, scope in (("scorecard", "airline"), ("daily", "day"), ("daily_by_airline", "day_airline")):
        for row in report[key]:
            airline = str(row["airline"]) if scope != "day" else None
            day = row["tanggal"] if scope != "airline" else None
            suffix = ":".join(str(v) for v in (day, airline) if v is not None)
            summaries.append((run_id, f"{scope}:{suffix}", scope, airline, day, write.as_json(row)))
    return flights, summaries


def test_payload_identity_duplicate_evidence_and_summary(flight_records, make_frame):
    frame = make_frame(flight_records)
    frame.index = [99, 11, 76, 38, 24, 52]
    frame["id"] = "same-source-id"  # Identity must never depend on source IDs.
    checked = rows.build(frame)
    report = reports.build(checked)
    flights, summaries = write.payloads(checked, report, "run")
    assert (flights, summaries) == _reference_payloads_before_positional_alignment(
        checked, report, "run"
    )
    assert len(flights) == 6
    assert [r[1] for r in flights] == [1, 2, 3, 4, 5, 6]
    for saved, (idx, source) in zip(flights, checked.frame.iterrows()):
        result = json.loads(saved[-1])
        assert result["title"].startswith(str(source["FLT_NUMBER"]))
        assert result["isi"] == checked.flags.at[idx, "ISI"]
        assert result["lengkap"] == bool(checked.flags.at[idx, "LENGKAP"])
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
        write.payloads(checked, {**report, "display_rows": []}, "run")


def test_duplicate_group_sha_is_computed_once_per_group(monkeypatch, flight_records, make_frame):
    frame = make_frame(flight_records)
    checked = rows.build(frame)
    report = reports.build(checked)
    original_sha = hashlib.sha256
    inputs = []

    def counted_sha(value=b""):
        inputs.append(value)
        return original_sha(value)

    monkeypatch.setattr(write.hashlib, "sha256", counted_sha)
    flights, _ = write.payloads(checked, report, "run")
    group_ids = {row[13] for row in flights if row[11]}
    assert len(inputs) == len(group_ids)


def test_trailing_airline_spaces_group_results_cleanly(make_frame, make_record):
    records = [make_record(airlines_id="ZX"), make_record(airlines_id="ZX  ")]
    frame = make_frame(records)
    frame.index = [17, 4]
    checked = rows.build(frame)
    report = reports.build(checked)
    flights, summaries = write.payloads(checked, report, "run")

    assert frame["airlines_id"].tolist() == ["ZX", "ZX  "]
    assert [(row["airline"], row["flights"]) for row in report["scorecard"]] == [("ZX", 2)]
    assert [row[1] for row in summaries if row[2] == "day_airline"] == ["day_airline:2026-08-01:ZX"]
    assert [row[4] for row in flights] == ["ZX", "ZX"]
    assert [json.loads(row[-1])["airline"] for row in flights] == ["ZX", "ZX"]


def test_month_validation_preserves_unreadable_rows(make_frame, make_record):
    frame = make_frame([make_record(), make_record(FLT_DATE="bad")])
    write.validate_month(frame, date(2026, 8, 1))
    checked = rows.build(frame)
    report = reports.build(checked)
    saved, _ = write.payloads(checked, report, "run")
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


def test_worker_rejects_noncallable_loader_before_opening_databases():
    connector = Mock(side_effect=AssertionError("database was opened"))
    with pytest.raises(TypeError, match="callable"):
        worker.run(date(2026, 8, 1), None, connect=connector)  # type: ignore[arg-type]
    connector.assert_not_called()


def test_worker_only_ingests_raw_source_and_never_builds_dashboard(monkeypatch):
    from store import source as source_store

    run_id = "00000000-0000-4000-8000-000000000021"
    records = [{"id": "source-record", "unused_source_field": "preserved"}]
    load_records = Mock(return_value=records)
    expected = {
        "run_id": run_id, "month": "2026-08", "source": "hubnet",
        "status": "completed", "record_count": 1,
    }
    ingest = Mock(return_value=expected)
    monkeypatch.setattr(source_store, "ingest_from_loader", ingest)
    monkeypatch.setattr(rows, "build", Mock(side_effect=AssertionError("worker ran checker")))
    monkeypatch.setattr(reports, "build", Mock(side_effect=AssertionError("worker built report")))
    connector = Mock(side_effect=AssertionError("worker opened a database directly"))

    result = worker.run(
        date(2026, 8, 1), load_records, source="hubnet", connect=connector, run_id=run_id,
    )

    assert result == RunOutcome(
        run_id=run_id, status=RunStatus.INGESTED,
        month="2026-08", source="hubnet", record_count=1,
    )
    ingest.assert_called_once()
    assert ingest.call_args.args == (load_records, date(2026, 8, 1), "hubnet", run_id)
    assert ingest.call_args.kwargs["connect"] is connector
    ingest.call_args.kwargs["on_started"]({"run_id": run_id})
    assert connector.call_count == 0


def test_worker_main_masks_exception_messages_on_failure(monkeypatch, capsys):
    def broken_run(*args, **kwargs):
        raise ValueError("secret-in-source-response")

    monkeypatch.setattr(worker, "run", broken_run)
    assert worker.main(["--month", "2026-08", "--file", "synthetic.json"]) == 1
    output = capsys.readouterr()
    assert "Worker gagal (ValueError)" in output.err
    assert "secret-in-" not in output.err
    assert "Ingested run:" not in output.out


def test_publication_rollback_before_switch_on_child_write_failure(monkeypatch, flight_records, make_frame):
    conn = Mock()
    checked = rows.build(make_frame(flight_records))
    calls = []
    monkeypatch.setattr(write, "assert_lock", lambda c: None)
    def sql(c, query, params=(), many=False):
        calls.append(query)
        if "FOR UPDATE" in query:
            return [("running", date(2026, 8, 1))]
        if query.startswith("SELECT run_id FROM runs"):
            assert params == (date(2026, 8, 1), "attempt")
            return [("previous",)]
        if query.startswith("DELETE FROM"):
            assert params == ("previous",)
        if "INSERT INTO summaries" in query:
            raise RuntimeError("injected child write failure")
        return []
    monkeypatch.setattr(write, "execute", sql)
    with pytest.raises(RuntimeError, match="injected"):
        write.publish(conn, "attempt", checked, reports.build(checked))
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    deletes = [query.split()[2] for query in calls if query.startswith("DELETE FROM")]
    assert deletes == ["flights", "summaries"]
    assert calls.index(next(q for q in calls if q.startswith("INSERT INTO"))) > max(
        i for i, query in enumerate(calls) if query.startswith("DELETE FROM")
    )
    assert not any(query.startswith("UPDATE runs SET status=") for query in calls)


def test_publish_writes_only_flights_and_summaries(monkeypatch, flight_records, make_frame):
    conn = Mock()
    checked = rows.build(make_frame(flight_records))
    report = reports.build(checked)
    expected_flights, expected_summaries = write.payloads(checked, report, "attempt")
    calls = []
    monkeypatch.setattr(write, "assert_lock", lambda c: None)

    def sql(c, query, params=(), many=False):
        calls.append(query)
        if "FOR UPDATE" in query:
            return [("running", date(2026, 8, 1))]
        if query.startswith("SELECT run_id FROM runs"):
            return [("previous",)]
        if query.startswith("SELECT COUNT(*) FROM flights"):
            return [(len(expected_flights),)]
        if query.startswith("SELECT COUNT(*) FROM summaries"):
            return [(len(expected_summaries),)]
        return []

    monkeypatch.setattr(write, "execute", sql)
    write.publish(conn, "attempt", checked, report)
    conn.commit.assert_called_once()
    deletes = [query.split()[2] for query in calls if query.startswith("DELETE FROM")]
    assert deletes == ["flights", "summaries"]
    inserts = [query.split()[2] for query in calls if query.startswith("INSERT INTO")]
    assert inserts == ["flights", "summaries"]
