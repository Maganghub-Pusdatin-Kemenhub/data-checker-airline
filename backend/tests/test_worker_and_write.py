"""Portable boundary checks; actual InnoDB behavior is tested separately."""

import argparse
import hashlib
import json
from datetime import date
from unittest.mock import Mock

import fingerprints
import pandas as pd
import pytest
import worker
from store import write
from store.errors import RunOutcome, RunStatus
from etl_trace import Trace
from checker import reports, rows


def _reference_payloads_before_positional_alignment(checked, report, run_id):
    """Baseline row assembly used to prove the optimized tuples stay identical."""
    frame, flags, nat = checked.frame, checked.flags, checked.nationalities
    is_finding = ~flags["LENGKAP"] | flags["ISI"].ne("Valid") | flags["DUP"]
    display = {}
    for mask, name in ((is_finding, "findings"), (~is_finding, "valid_rows")):
        indices = frame.loc[mask].sort_values(["FLT_DATE", "id"], kind="mergesort").index
        if len(indices) != len(report[name]):
            raise ValueError("reference display length mismatch")
        display.update(zip(indices, report[name]))
    positions = {idx: pos for pos, idx in enumerate(frame.index, 1)}
    flights, flag_rows, nationality = [], [], []
    for idx, row in frame.iterrows():
        f = flags.loc[idx]
        duplicate = bool(f["DUP"])
        duplicate_key = [row[k].date() if k == "FLT_DATE" and pd.notna(row[k]) else row[k]
                         for k in write.KEY]
        group = hashlib.sha256(write.as_json(duplicate_key).encode()).hexdigest() if duplicate else None
        flights.append((run_id, positions[idx], write.text(row.get("id")), write.text(row.get("ref_id")),
            write.text(row.get("airlines_id")), write.text(row.get("FLT_NUMBER")),
            None if pd.isna(row["FLT_DATE"]) else row["FLT_DATE"].date(),
            write.text(row.get("ORI")), write.text(row.get("DEST")), bool(f["LENGKAP"]),
            f["ISI"], duplicate, bool(is_finding.at[idx]), group,
            write.as_json({k: v for k, v in row.items() if not k.endswith("_N")}), write.as_json(display[idx])))
        flag_rows.extend((run_id, positions[idx], code) for code, value in f.items()
                         if code.startswith(("MISS_", "FORMAT_", "WARN_")) and bool(value))
    entry_counts = {}
    for row in nat.itertuples(index=False):
        pos = positions[row.idx]
        entry_counts[pos] = entry_counts.get(pos, 0) + 1
        nationality.append((run_id, pos, entry_counts[pos], write.text(row.raw), write.text(row.pax_raw),
            write.clean(row.mapped), write.clean(row.pax), bool(row.spec_ok), bool(row.pax_present),
            bool(row.pax_notnum), bool(row.pax_negatif)))
    summaries = [(run_id, "global", "global", None, None, write.as_json({
        k: report[k] for k in ("kpis", "metrics", "insights", "findings_total_by_airline")}))]
    for key, scope in (("scorecard", "airline"), ("daily", "day"), ("daily_by_airline", "day_airline")):
        for row in report[key]:
            airline = str(row["airline"]) if scope != "day" else None
            day = row["tanggal"] if scope != "airline" else None
            suffix = ":".join(str(v) for v in (day, airline) if v is not None)
            summaries.append((run_id, f"{scope}:{suffix}", scope, airline, day, write.as_json(row)))
    return flights, nationality, flag_rows, summaries


def test_payload_identity_duplicate_evidence_and_summary(flight_records, make_frame):
    frame = make_frame(flight_records)
    frame.index = [99, 11, 76, 38, 24, 52]
    frame["id"] = "same-source-id"  # Identity must never depend on source IDs.
    checked = rows.build(frame)
    report = reports.build(checked)
    flights, nationalities, flags, summaries = write.payloads(checked, report, "run")
    assert (flights, nationalities, flags, summaries) == _reference_payloads_before_positional_alignment(
        checked, report, "run"
    )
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
    flights, _, _, _ = write.payloads(checked, report, "run")
    group_ids = {row[13] for row in flights if row[11]}
    assert len(inputs) == len(group_ids)


def test_trailing_airline_spaces_group_results_and_preserve_submitted_codes(make_frame, make_record):
    records = [make_record(airlines_id="ZX"), make_record(airlines_id="ZX  ")]
    frame = make_frame(records)
    frame.index = [17, 4]
    checked = rows.build(frame)
    report = reports.build(checked)
    flights, _, _, summaries = write.payloads(checked, report, "run")
    dashboard_flights, _, _, dashboard_summaries = write.payloads(
        checked, report, "run", include_source=False,
    )

    assert frame["airlines_id"].tolist() == ["ZX", "ZX  "]
    assert [(row["airline"], row["flights"]) for row in report["scorecard"]] == [("ZX", 2)]
    assert [row[1] for row in summaries if row[2] == "day_airline"] == ["day_airline:2026-08-01:ZX"]
    assert [row[4] for row in flights] == ["ZX", "ZX"]
    assert [json.loads(row[-1])["airline"] for row in flights] == ["ZX", "ZX"]
    assert [json.loads(row[-2])["airlines_id"] for row in flights] == ["ZX", "ZX  "]
    assert dashboard_flights == [row[:-2] + row[-1:] for row in flights]
    assert dashboard_summaries == summaries


def test_non_colliding_trailing_airline_spaces_are_normalized_on_publish_and_preserved_for_recovery(
    make_frame, make_record
):
    records = [make_record(airlines_id="ZX "), make_record(airlines_id="ZY")]
    frame = make_frame(records)

    published = rows.build(frame)
    published_report = reports.build(published)
    pub_flights, _, _, pub_summaries = write.payloads(published, published_report, "new-run")
    assert published.submitted_airline_codes == {0: "ZX "}
    assert [(row["airline"], row["flights"]) for row in published_report["scorecard"]] == [("ZX", 1), ("ZY", 1)]
    assert [row[4] for row in pub_flights] == ["ZX", "ZY"]
    assert [json.loads(row[-2])["airlines_id"] for row in pub_flights] == ["ZX ", "ZY"]
    assert any(row[1] == "day_airline:2026-08-01:ZX" for row in pub_summaries)

    recovered = rows.build(frame, preserve_airline_codes=True)
    recovered_report = reports.build(recovered)
    rec_flights, _, _, rec_summaries = write.payloads(
        recovered, recovered_report, "hist-run", include_source=False, include_detail_tables=False
    )
    assert recovered.submitted_airline_codes == {}
    assert recovered.frame["airlines_id"].tolist() == ["ZX ", "ZY"]
    assert [(row["airline"], row["flights"]) for row in recovered_report["scorecard"]] == [("ZX ", 1), ("ZY", 1)]
    assert [row[4] for row in rec_flights] == ["ZX ", "ZY"]
    assert any(row[1] == "day_airline:2026-08-01:ZX " for row in rec_summaries)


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


def test_start_run_accepts_a_canonical_caller_uuid(monkeypatch):
    conn = Mock()
    calls = []
    monkeypatch.setattr(write, "assert_lock", Mock())
    monkeypatch.setattr(write, "execute", lambda c, sql, params=(): calls.append((sql, params)) or [])
    run_id = write.start_run(conn, date(2026, 8, 1), "hubnet", "00000000-0000-4000-8000-000000000001")
    assert run_id == "00000000-0000-4000-8000-000000000001"
    insert = next((sql, params) for sql, params in calls if "INSERT INTO runs" in sql)
    assert insert[1][:3] == (run_id, date(2026, 8, 1), "hubnet")
    conn.commit.assert_called_once()


def test_start_run_rejects_an_invalid_caller_uuid_without_insert(monkeypatch):
    conn = Mock()
    calls = []
    monkeypatch.setattr(write, "assert_lock", Mock())
    monkeypatch.setattr(write, "execute", lambda c, sql, params=(): calls.append(sql) or [])
    with pytest.raises(ValueError, match="UUID"):
        write.start_run(conn, date(2026, 8, 1), "hubnet", "not-a-uuid")
    assert not any("INSERT INTO runs" in sql for sql in calls)
    conn.commit.assert_not_called()


def test_find_reusable_result_requires_exact_root_identity(monkeypatch):
    conn = Mock()
    input_hash, processing_hash = b"i" * 32, b"p" * 32
    published = object()
    row = ("root-run", date(2026, 8, 1), "superseded", 5, input_hash,
           processing_hash, "2026-10-01T00:00:00Z", 63284, published)
    calls = []
    monkeypatch.setattr(write, "assert_lock", Mock())
    monkeypatch.setattr(write, "execute", lambda c, sql, params=(): calls.append((sql, params)) or [row])
    result = write.find_reusable_result(conn, date(2026, 8, 1), input_hash, processing_hash, 5)
    assert result["run_id"] == "root-run"
    assert result["status"] == "superseded"
    assert result["input_digest"] == input_hash
    assert result["processing_digest"] == processing_hash
    sql, params = calls[0]
    assert "result_run_id IS NULL" in sql
    assert "status IN ('published','superseded')" in sql
    assert params == (date(2026, 8, 1), 5, input_hash, processing_hash)


def test_set_run_digests_preserves_existing_value_and_rejects_replacement(monkeypatch):
    conn = Mock()
    run_id = "00000000-0000-4000-8000-000000000011"
    input_hash, processing_hash = b"i" * 32, b"p" * 32
    calls = []
    monkeypatch.setattr(write, "assert_lock", Mock())

    def sql(c, statement, params=()):
        calls.append((statement, params))
        if statement.startswith("SELECT status,input_digest"):
            return [("running", None, processing_hash)]
        return []

    monkeypatch.setattr(write, "execute", sql)
    write.set_run_digests(conn, run_id, input_digest=input_hash)
    update = next((statement, params) for statement, params in calls if statement.startswith("UPDATE"))
    assert update[1] == (input_hash, processing_hash, run_id)
    conn.commit.assert_called_once()

    calls.clear()
    conn.reset_mock()
    with pytest.raises(ValueError, match="tidak boleh diganti"):
        write.set_run_digests(conn, run_id, processing_digest=b"x" * 32)
    assert not any(statement.startswith("UPDATE") for statement, _ in calls)
    conn.commit.assert_not_called()


def test_publish_reference_updates_only_run_metadata_and_active_version(monkeypatch):
    conn = Mock()
    run_id = "00000000-0000-4000-8000-000000000012"
    root_id = "00000000-0000-4000-8000-000000000013"
    input_hash, processing_hash = b"i" * 32, b"p" * 32
    calls = []
    monkeypatch.setattr(write, "assert_lock", Mock())

    def sql(c, statement, params=()):
        calls.append((statement, params))
        if "SELECT period_month,status,schema_version" in statement:
            return [(date(2026, 8, 1), "running", 5, input_hash, processing_hash, None)]
        if "SELECT run_id,period_month,status,schema_version" in statement:
            return [(root_id, date(2026, 8, 1), "superseded", 5, input_hash,
                     processing_hash, "stamp", 63284, None)]
        if statement.startswith("SELECT COUNT(*) FROM flights"):
            return [(63284,)]
        if statement.startswith("SELECT 1 FROM summaries"):
            return [(1,)]
        return []

    monkeypatch.setattr(write, "execute", sql)
    write.publish_reference(conn, run_id, root_id)
    statements = [statement for statement, _ in calls]
    assert any("UPDATE runs SET status='superseded'" in statement for statement in statements)
    alias = next((statement, params) for statement, params in calls
                 if "result_run_id=%s" in statement)
    assert alias[1] == (63284, "stamp", root_id, run_id)
    assert not any(statement.startswith(("INSERT INTO flights", "INSERT INTO flags",
                                        "INSERT INTO nationality_entries", "INSERT INTO summaries"))
                   for statement in statements)
    conn.commit.assert_called_once()
    conn.rollback.assert_not_called()


def test_publish_reference_rejects_incomplete_root_before_switch(monkeypatch):
    conn = Mock()
    run_id = "00000000-0000-4000-8000-000000000017"
    root_id = "00000000-0000-4000-8000-000000000018"
    input_hash, processing_hash = b"i" * 32, b"p" * 32
    statements = []
    monkeypatch.setattr(write, "assert_lock", Mock())

    def sql(c, statement, params=()):
        statements.append(statement)
        if "SELECT period_month,status,schema_version" in statement:
            return [(date(2026, 8, 1), "running", 5, input_hash, processing_hash, None)]
        if "SELECT run_id,period_month,status,schema_version" in statement:
            return [(root_id, date(2026, 8, 1), "superseded", 5, input_hash,
                     processing_hash, "stamp", 63284, None)]
        if statement.startswith("SELECT COUNT(*) FROM flights"):
            return [(63283,)]
        if statement.startswith("SELECT 1 FROM summaries"):
            return [(1,)]
        return []

    monkeypatch.setattr(write, "execute", sql)
    with pytest.raises(ValueError, match="tidak lengkap"):
        write.publish_reference(conn, run_id, root_id)
    assert not any(statement.startswith("UPDATE runs") for statement in statements)
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()


def test_run_id_replay_returns_existing_terminal_run_without_recomputing(monkeypatch):
    from contextlib import nullcontext

    conn, load = Mock(), Mock()
    monkeypatch.setattr(write, "worker_lock", lambda c: nullcontext())
    existing = {"run_id": "00000000-0000-4000-8000-000000000001", "month": "2026-08",
                "status": "failed", "phase": "Gagal", "pct": 5, "error": "ValueError"}
    get_run = Mock(return_value=existing)
    recover = Mock()
    start = Mock()
    monkeypatch.setattr(write, "get_run", get_run)
    monkeypatch.setattr(write, "recover_interrupted", recover)
    monkeypatch.setattr(write, "start_run", start)
    with pytest.raises(write.RunAlreadyExists) as exc:
        worker.run(date(2026, 8, 1), load, source="hubnet", connect=lambda: conn,
                   run_id=existing["run_id"])
    assert exc.value.run == existing
    get_run.assert_called_once_with(conn, existing["run_id"])
    recover.assert_not_called()
    start.assert_not_called()
    load.assert_not_called()
    conn.close.assert_called_once()


def test_run_id_replay_marks_unlocked_running_row_failed_then_returns_it(monkeypatch):
    from contextlib import nullcontext

    conn, load = Mock(), Mock()
    run_id = "00000000-0000-4000-8000-000000000002"
    monkeypatch.setattr(write, "worker_lock", lambda c: nullcontext())
    get_run = Mock(side_effect=[
        {"run_id": run_id, "month": "2026-08", "status": "running", "phase": "Memuat sumber", "pct": 5, "error": None},
        {"run_id": run_id, "month": "2026-08", "status": "failed", "phase": "Terputus", "pct": 5, "error": "Worker sebelumnya terputus sebelum publikasi."},
    ])
    monkeypatch.setattr(write, "get_run", get_run)
    recover = Mock()
    monkeypatch.setattr(write, "recover_interrupted", recover)
    with pytest.raises(write.RunAlreadyExists) as exc:
        worker.run(date(2026, 8, 1), load, source="hubnet", connect=lambda: conn, run_id=run_id)
    assert exc.value.run["status"] == "failed"
    recover.assert_called_once_with(conn)
    load.assert_not_called()
    conn.close.assert_called_once()


def test_worker_busy_does_not_load_or_create_run(monkeypatch):
    conn, load = Mock(), Mock()
    monkeypatch.setattr(write, "execute", lambda c, sql, params=(): [("db",)] if "DATABASE()" in sql else [(0,)])
    with pytest.raises(write.WorkerBusy):
        worker.run(date(2026, 8, 1), load, connect=lambda: conn)
    load.assert_not_called()
    conn.commit.assert_not_called()
    conn.close.assert_called_once()


def test_raw_input_always_recomputes_even_when_legacy_reuse_would_match(monkeypatch, tmp_path, make_frame):
    from contextlib import nullcontext

    conn = Mock()
    run_id = "00000000-0000-4000-8000-000000000014"
    root_id = "00000000-0000-4000-8000-000000000015"
    records = [{"id": "source-record", "unused_source_field": "included"}]
    input_hash, processing_hash = b"i" * 32, b"p" * 32
    monkeypatch.setattr(write, "worker_lock", lambda c: nullcontext())
    monkeypatch.setattr(write, "get_run", Mock(return_value=None))
    monkeypatch.setattr(write, "recover_interrupted", Mock())
    monkeypatch.setattr(write, "start_run", Mock(return_value=run_id))
    digests = Mock()
    monkeypatch.setattr(write, "set_run_digests", digests)
    monkeypatch.setattr(fingerprints, "processing_digest", Mock(return_value=processing_hash))
    monkeypatch.setattr(fingerprints, "input_digest", Mock(return_value=input_hash))
    monkeypatch.setattr(write, "find_reusable_result", Mock(return_value={"run_id": root_id}))
    publish_reference = Mock()
    monkeypatch.setattr(write, "publish_reference", publish_reference)
    load_records = Mock(return_value=records)
    normalize_records = Mock(return_value=make_frame())
    publish = Mock()
    monkeypatch.setattr(write, "publish", publish)
    monkeypatch.setattr(write, "progress", Mock())

    with Trace(tmp_path, "2026-08") as trace:
        result = worker.run(date(2026, 8, 1), source="hubnet", connect=lambda: conn,
                            run_id=run_id, load_records=load_records,
                            normalize_records=normalize_records)

    publish.assert_called_once()
    events = [json.loads(line) for line in trace.path.read_text(encoding="utf-8").splitlines()]
    fingerprint_events = [event for event in events if event["operation"] in
                          ("fingerprint.processing", "fingerprint.input", "db.write.reuse_lookup")]
    assert fingerprint_events == []
    assert any(event["run_id"] == run_id for event in events)
    conn.close.assert_called_once()
    assert result == RunOutcome(run_id, RunStatus.PUBLISHED, month="2026-08", source="hubnet")


def test_raw_input_without_reusable_result_runs_normal_pipeline(monkeypatch, make_frame):
    from contextlib import nullcontext

    conn = Mock()
    run_id = "00000000-0000-4000-8000-000000000016"
    records, frame = [{"id": "source-record"}], make_frame()
    input_hash, processing_hash = b"i" * 32, b"p" * 32
    monkeypatch.setattr(write, "worker_lock", lambda c: nullcontext())
    monkeypatch.setattr(write, "get_run", Mock(return_value=None))
    monkeypatch.setattr(write, "recover_interrupted", Mock())
    monkeypatch.setattr(write, "start_run", Mock(return_value=run_id))
    monkeypatch.setattr(write, "set_run_digests", Mock())
    monkeypatch.setattr(fingerprints, "processing_digest", Mock(return_value=processing_hash))
    monkeypatch.setattr(fingerprints, "input_digest", Mock(return_value=input_hash))
    reusable = Mock(return_value=None)
    monkeypatch.setattr(write, "find_reusable_result", reusable)
    publish = Mock()
    monkeypatch.setattr(write, "publish", publish)
    monkeypatch.setattr(write, "progress", Mock())
    normalize = Mock(return_value=frame)

    result = worker.run(date(2026, 8, 1), source="hubnet", connect=lambda: conn,
                        load_records=lambda: records, normalize_records=normalize)
    assert result == RunOutcome(run_id, RunStatus.PUBLISHED, month="2026-08", source="hubnet")
    normalize.assert_called_once_with(records)
    reusable.assert_not_called()
    publish.assert_called_once()


def test_split_worker_rejects_frame_loader_before_opening_databases(monkeypatch):
    from store import connection
    monkeypatch.setattr(connection, "split_enabled", lambda: True)
    connector = Mock(side_effect=AssertionError("database was opened"))
    with pytest.raises(TypeError, match="raw records"):
        worker.run(date(2026, 8, 1), load_frame=lambda: None, connect=connector)
    connector.assert_not_called()


def test_split_worker_only_ingests_raw_source_and_never_builds_dashboard(monkeypatch):
    from store import connection, source as source_store

    run_id = "00000000-0000-4000-8000-000000000021"
    records = [{"id": "source-record", "unused_source_field": "preserved"}]
    load_records = Mock(return_value=records)
    expected = {
        "run_id": run_id, "month": "2026-08", "source": "hubnet",
        "status": "completed", "record_count": 1,
    }
    ingest = Mock(return_value=expected)
    monkeypatch.setattr(connection, "split_enabled", lambda: True)
    monkeypatch.setattr(source_store, "ingest_from_loader", ingest)
    monkeypatch.setattr(rows, "build", Mock(side_effect=AssertionError("worker ran checker")))
    monkeypatch.setattr(reports, "build", Mock(side_effect=AssertionError("worker built report")))
    connector = Mock(side_effect=AssertionError("worker opened a database directly"))

    result = worker.run(
        date(2026, 8, 1), source="hubnet", connect=connector, run_id=run_id,
        load_records=load_records,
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
        if query.startswith("SELECT run_id FROM runs"):
            assert params == (date(2026, 8, 1), "attempt")
            return [("previous",)]
        if query.startswith("DELETE FROM"):
            assert params == ("previous",)
        if "INSERT INTO flags" in query:
            raise RuntimeError("injected child write failure")
        return []
    monkeypatch.setattr(write, "execute", sql)
    with pytest.raises(RuntimeError, match="injected"):
        write.publish(conn, "attempt", checked, reports.build(checked))
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    deletes = [query.split()[2] for query in calls if query.startswith("DELETE FROM")]
    assert deletes == ["flags", "nationality_entries", "flights", "summaries"]
    assert calls.index(next(q for q in calls if q.startswith("INSERT INTO"))) > max(
        i for i, query in enumerate(calls) if query.startswith("DELETE FROM")
    )
    assert not any(query.startswith("UPDATE runs SET status=") for query in calls)


def test_publish_without_detail_tables_skips_flags_and_nationality_entries(monkeypatch, flight_records, make_frame):
    conn = Mock()
    checked = rows.build(make_frame(flight_records))
    report = reports.build(checked)
    expected_flights, _, _, expected_summaries = write.payloads(
        checked, report, "attempt", include_source=False, include_detail_tables=False
    )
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
    write.publish(conn, "attempt", checked, report, include_source=False, include_detail_tables=False)
    conn.commit.assert_called_once()
    assert not any("flags" in query or "nationality_entries" in query for query in calls)
    deletes = [query.split()[2] for query in calls if query.startswith("DELETE FROM")]
    assert deletes == ["flights", "summaries"]
    inserts = [query.split()[2] for query in calls if query.startswith("INSERT INTO")]
    assert inserts == ["flights", "summaries"]
