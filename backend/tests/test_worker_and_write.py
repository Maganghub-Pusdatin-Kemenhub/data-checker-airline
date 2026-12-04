"""Portable boundary checks; actual InnoDB behavior is tested separately."""

import argparse
from datetime import date
import hashlib
import json
from unittest.mock import MagicMock, Mock
from uuid import UUID

import mysql.connector
import pandas as pd
import pytest

from checker import reports, rules
import ingest
from store import db, source as source_store, write
import worker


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
        duplicate_key = [row[k].date() if k == "FLT_DATE" and pd.notna(row[k]) else row[k] for k in rules.KEY]
        group = hashlib.sha256(reports.as_json(duplicate_key).encode()).hexdigest() if duplicate else None
        def text(v):
            return None if reports.clean(v) is None else str(reports.clean(v))
        flights.append((
            run_id, frame.index.get_loc(idx) + 1, text(row.get("id")), text(row.get("ref_id")),
            text(row.get("airlines_id")), text(row.get("FLT_NUMBER")),
            None if pd.isna(row["FLT_DATE"]) else row["FLT_DATE"].date(),
            text(row.get("ORI")), text(row.get("DEST")), bool(f["LENGKAP"]),
            f["ISI"], duplicate, bool(is_finding.at[idx]), group, reports.as_json(display[idx]),
        ))
    summaries = [(run_id, "global", "global", None, None, reports.as_json({
        k: report[k] for k in ("kpis", "metrics", "findings_total_by_airline")
    }))]
    for key, scope in (("scorecard", "airline"), ("daily", "day"), ("daily_by_airline", "day_airline")):
        for row in report[key]:
            airline = str(row["airline"]) if scope != "day" else None
            day = row["tanggal"] if scope != "airline" else None
            suffix = ":".join(str(v) for v in (day, airline) if v is not None)
            summaries.append((run_id, f"{scope}:{suffix}", scope, airline, day, reports.as_json(row)))
    return flights, summaries


def test_payload_identity_duplicate_evidence_and_summary(flight_records, make_frame):
    frame = make_frame(flight_records)
    frame.index = [99, 11, 76, 38, 24, 52]
    frame["id"] = "same-source-id"
    checked = rules.build(frame)
    report = reports.build(checked)
    flights, summaries = reports.build_payloads(checked, report, "run")
    assert (flights, summaries) == _reference_payloads_before_positional_alignment(checked, report, "run")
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
    assert duplicates[0][13] == hashlib.sha256(reports.as_json(expected_key).encode()).hexdigest()
    global_report = json.loads(summaries[0][-1])
    assert global_report["metrics"] == report["metrics"]
    assert global_report["kpis"] == report["kpis"]
    assert len(summaries) == 1 + sum(len(report[k]) for k in ("scorecard", "daily", "daily_by_airline"))
    assert json.loads(reports.as_json({"empty": float("nan"), "date": pd.NaT})) == {"empty": None, "date": None}
    with pytest.raises(ValueError, match="rincian"):
        reports.build_payloads(checked, {**report, "display_rows": []}, "run")


def test_duplicate_group_sha_is_computed_once_per_group(monkeypatch, flight_records, make_frame):
    frame = make_frame(flight_records)
    checked = rules.build(frame)
    report = reports.build(checked)
    original_sha = hashlib.sha256
    inputs = []

    def counted_sha(value=b""):
        inputs.append(value)
        return original_sha(value)

    monkeypatch.setattr(reports.hashlib, "sha256", counted_sha)
    flights, _ = reports.build_payloads(checked, report, "run")
    group_ids = {row[13] for row in flights if row[11]}
    assert len(inputs) == len(group_ids)


def test_trailing_airline_spaces_group_results_cleanly(make_frame, make_record):
    records = [make_record(airlines_id="ZX"), make_record(airlines_id="ZX  ")]
    frame = make_frame(records)
    frame.index = [17, 4]
    checked = rules.build(frame)
    report = reports.build(checked)
    flights, summaries = reports.build_payloads(checked, report, "run")

    assert frame["airlines_id"].tolist() == ["ZX", "ZX  "]
    assert [(row["airline"], row["flights"]) for row in report["scorecard"]] == [("ZX", 2)]
    assert [row[1] for row in summaries if row[2] == "day_airline"] == ["day_airline:2026-08-01:ZX"]
    assert [row[4] for row in flights] == ["ZX", "ZX"]
    assert [json.loads(row[-1])["airline"] for row in flights] == ["ZX", "ZX"]


def test_month_validation_preserves_unreadable_rows(make_frame, make_record):
    frame = make_frame([make_record(), make_record(FLT_DATE="bad")])
    worker.validate_month(frame, date(2026, 8, 1))
    checked = rules.build(frame)
    report = reports.build(checked)
    saved, _ = reports.build_payloads(checked, report, "run")
    assert len(saved) == 2 and saved[1][6] is None
    assert "MISS_FLT_DATE" in json.loads(saved[1][-1])["flags"]
    assert all(day["tanggal"] != "NaT" for day in report["daily_by_airline"])
    with pytest.raises(ValueError, match="kosong"):
        worker.validate_month(frame.iloc[:0], date(2026, 8, 1))
    with pytest.raises(ValueError, match="luar bulan"):
        worker.validate_month(frame, date(2026, 9, 1))
    with pytest.raises(ValueError, match="Tidak ada tanggal"):
        worker.validate_month(frame.iloc[1:], date(2026, 8, 1))
    assert worker.parse_month("2026-08") == date(2026, 8, 1)
    for invalid in ("2026-8", "2026-13", "2026-08-01"):
        with pytest.raises(argparse.ArgumentTypeError):
            worker.parse_month(invalid)


def test_worker_rejects_noncallable_loader_before_opening_databases():
    connector = Mock(side_effect=AssertionError("database was opened"))
    with pytest.raises(TypeError, match="callable"):
        worker.run(date(2026, 8, 1), None, connect=connector)  # type: ignore[arg-type]
    connector.assert_not_called()


def test_worker_single_pass_archives_db1_publishes_db2_and_prunes_old_payloads(monkeypatch, flight_records):
    run_id = "00000000-0000-4000-8000-000000000021"
    db2 = Mock()
    db1 = Mock()
    db1_prune = Mock()
    roles = []

    def connector(role):
        roles.append(role)
        if role == "dashboard_writer":
            return db2
        if role == "source":
            return db1 if roles.count("source") == 1 else db1_prune
        raise AssertionError(f"unexpected role {role}")

    events = []
    monkeypatch.setattr(db, "acquire_lock", lambda c: f"lock-{id(c)}")
    monkeypatch.setattr(db, "release_lock", lambda c, n: events.append(("release", n)))
    monkeypatch.setattr(write, "recover_interrupted", lambda c: events.append("db2_recover") or 0)
    monkeypatch.setattr(write, "start_run", lambda c, rid, m, src: {
        "run_id": rid, "month": m.strftime("%Y-%m"), "status": "running",
        "running": True, "pct": 5, "fase": "Memulai pemeriksaan", "error": None, "result_available": False,
    })
    monkeypatch.setattr(write, "progress", lambda c, rid, p, pct: events.append(("progress", pct)))
    monkeypatch.setattr(source_store, "recover_interrupted", lambda c: events.append("db1_recover") or 0)
    monkeypatch.setattr(source_store, "save_run", lambda c, rid, m, src, enc: events.append(("save_db1", len(enc))) or {})
    monkeypatch.setattr(write, "publish", lambda c, rid, f, s, cnt, stamp: events.append(("publish_db2", cnt)))
    monkeypatch.setattr(source_store, "prune_older_payloads", lambda c, m, rid: events.append(("prune_db1", rid)) or 1)

    started_calls = []
    outcome = worker.run(
        date(2026, 8, 1), lambda: flight_records, source="hubnet",
        connect=connector, run_id=run_id, on_started=started_calls.append,
    )

    assert outcome["status"] == "published"
    assert outcome["run_id"] == run_id
    assert len(started_calls) == 1 and started_calls[0]["status"] == "running"
    assert roles == ["source", "dashboard_writer", "source"]
    assert ("save_db1", len(flight_records)) in events
    assert ("publish_db2", len(flight_records)) in events
    assert ("prune_db1", run_id) in events
    assert events.index(("save_db1", len(flight_records))) < events.index(("publish_db2", len(flight_records)))
    assert events.index(("publish_db2", len(flight_records))) < events.index(("prune_db1", run_id))
    db1.close.assert_called_once()
    db1_prune.close.assert_called_once()
    db2.close.assert_called_once()


def test_worker_db1_down_never_calls_hubnet_or_db2(monkeypatch):
    def broken_connector(role):
        if role == "source":
            raise mysql.connector.InterfaceError("DB1 unreachable")
        raise AssertionError(f"DB2 should not be touched when DB1 is down ({role})")

    loader = Mock(side_effect=AssertionError("Hubnet/loader must not be called when DB1 is down"))
    with pytest.raises(mysql.connector.InterfaceError, match="DB1 unreachable"):
        worker.run(date(2026, 8, 1), loader, source="hubnet", connect=broken_connector)
    loader.assert_not_called()


def test_worker_db2_down_still_archives_db1(monkeypatch, flight_records):
    run_id = "00000000-0000-4000-8000-000000000022"
    db1 = Mock()
    saved = []

    def connector(role):
        if role == "source":
            return db1
        raise mysql.connector.InterfaceError("DB2 down")

    monkeypatch.setattr(db, "acquire_lock", lambda c: "lock-db1")
    monkeypatch.setattr(db, "release_lock", lambda c, n: None)
    monkeypatch.setattr(source_store, "recover_interrupted", lambda c: 0)
    monkeypatch.setattr(source_store, "save_run", lambda c, rid, m, src, enc: saved.append((rid, len(enc))) or {})

    with pytest.raises(mysql.connector.InterfaceError, match="DB2 down"):
        worker.run(date(2026, 8, 1), lambda: flight_records, source="hubnet", connect=connector, run_id=run_id)

    assert saved == [(run_id, len(flight_records))]
    db1.close.assert_called_once()


def test_worker_main_masks_exception_messages_and_returns_busy_exit_code(monkeypatch, capsys):
    def broken_run(*args, **kwargs):
        raise ValueError("secret-in-source-response")

    monkeypatch.setattr(worker, "run", broken_run)
    assert worker.main(["--month", "2026-08", "--file", "synthetic.json"]) == 1
    output = capsys.readouterr()
    assert "Worker gagal (ValueError)" in output.err
    assert "secret-in-" not in output.err

    def busy_run(*args, **kwargs):
        raise db.WorkerBusy("busy")

    monkeypatch.setattr(worker, "run", busy_run)
    assert worker.main(["--month", "2026-08", "--file", "synthetic.json"]) == 2


def test_publication_rollback_before_switch_on_child_write_failure(monkeypatch, flight_records, make_frame):
    conn = Mock()
    checked = rules.build(make_frame(flight_records))
    report = reports.build(checked)
    flight_rows, summary_rows = reports.build_payloads(checked, report, "attempt")
    calls = []
    monkeypatch.setattr(db, "assert_lock", lambda c: None)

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

    monkeypatch.setattr(db, "execute", sql)
    with pytest.raises(RuntimeError, match="injected"):
        write.publish(conn, "attempt", flight_rows, summary_rows, len(checked.frame), report["sumber_stempel"])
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
    checked = rules.build(make_frame(flight_records))
    report = reports.build(checked)
    expected_flights, expected_summaries = reports.build_payloads(checked, report, "attempt")
    calls = []
    monkeypatch.setattr(db, "assert_lock", lambda c: None)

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

    monkeypatch.setattr(db, "execute", sql)
    write.publish(conn, "attempt", expected_flights, expected_summaries, len(checked.frame), report["sumber_stempel"])
    conn.commit.assert_called_once()
    deletes = [query.split()[2] for query in calls if query.startswith("DELETE FROM")]
    assert deletes == ["flights", "summaries"]
    inserts = [query.split()[2] for query in calls if query.startswith("INSERT INTO")]
    assert inserts == ["flights", "summaries"]


def test_source_archive_readers_dedupe_latest_and_validate_integrity(monkeypatch):
    conn = Mock()
    aug_new = "00000000-0000-4000-8000-000000000032"
    aug_old = "00000000-0000-4000-8000-000000000031"
    jul_id = "00000000-0000-4000-8000-000000000030"

    monkeypatch.setattr(db, "execute", lambda c, q, p=(): [
        (jul_id, date(2026, 7, 1), "hubnet", 10, 4),
        (aug_new, date(2026, 8, 1), "hubnet", 25, 7),
        (aug_old, date(2026, 8, 1), "file", 20, 5),
    ])
    latest = source_store.list_latest_completed(conn)
    assert [item["run_id"] for item in latest] == [jul_id, aug_new]
    assert latest[1]["record_count"] == 25 and latest[1]["ingest_sequence"] == 7

    def sql_valid(c, query, params=()):
        if query.startswith("SELECT status,payload_deleted_at"):
            return [("completed", None, 2)]
        return [(b'{"id":"1"}',), ('{"id":"2"}',)]

    monkeypatch.setattr(db, "execute", sql_valid)
    assert source_store.load_records(conn, aug_new) == ['{"id":"1"}', '{"id":"2"}']

    monkeypatch.setattr(db, "execute", lambda c, q, p=(): [])
    with pytest.raises(db.MissingReport):
        source_store.load_records(conn, aug_new)

    monkeypatch.setattr(db, "execute", lambda c, q, p=(): [("failed", None, 0)])
    with pytest.raises(ValueError, match="bukan completed"):
        source_store.load_records(conn, aug_new)

    monkeypatch.setattr(db, "execute", lambda c, q, p=(): [("completed", "2026-08-02", 2)])
    with pytest.raises(db.ReplacedReport):
        source_store.load_records(conn, aug_new)

    def sql_mismatch(c, query, params=()):
        if query.startswith("SELECT status,payload_deleted_at"):
            return [("completed", None, 3)]
        return [('{"id":"1"}',)]

    monkeypatch.setattr(db, "execute", sql_mismatch)
    with pytest.raises(ValueError, match="tidak cocok record_count"):
        source_store.load_records(conn, aug_new)


def test_worker_rebuild_uses_db1_without_hubnet_or_db1_writes(monkeypatch, flight_records):
    src_id = "00000000-0000-4000-8000-000000000041"
    encoded = [json.dumps(row) for row in flight_records]
    roles = []
    db2, db1 = Mock(), Mock()

    def connector(role):
        roles.append(role)
        return db2 if role == "dashboard_writer" else db1

    monkeypatch.setattr(ingest, "fetch_month", Mock(side_effect=AssertionError("Hubnet must not be called")))
    monkeypatch.setattr(source_store, "recover_interrupted", Mock(side_effect=AssertionError("DB1 must not be mutated")))
    monkeypatch.setattr(source_store, "save_run", Mock(side_effect=AssertionError("DB1 must not be mutated")))
    monkeypatch.setattr(source_store, "prune_older_payloads", Mock(side_effect=AssertionError("DB1 must not be pruned")))
    monkeypatch.setattr(db, "acquire_lock", lambda c: f"lock-{id(c)}")
    monkeypatch.setattr(db, "release_lock", lambda c, n: None)
    monkeypatch.setattr(write, "recover_interrupted", lambda c: 0)
    monkeypatch.setattr(write, "progress", lambda c, rid, p, pct: None)
    monkeypatch.setattr(source_store, "load_records", lambda c, rid: encoded)

    monkeypatch.setattr(source_store, "list_latest_completed", lambda c, month=None: [])
    with pytest.raises(db.MissingReport):
        worker.rebuild(all_months=True, connect=connector)
    assert roles == ["dashboard_writer", "source"]

    monkeypatch.setattr(source_store, "list_latest_completed", lambda c, month=None: [{
        "run_id": src_id, "period_month": date(2026, 8, 1),
        "month": "2026-08", "source": "hubnet", "record_count": len(encoded), "ingest_sequence": 1,
    }])

    published_ids = []
    monkeypatch.setattr(write, "start_run", lambda c, rid, m, src: {
        "run_id": rid, "month": m.strftime("%Y-%m"), "status": "running",
        "running": True, "pct": 5, "fase": "Memulai pemeriksaan", "error": None, "result_available": False,
    })
    monkeypatch.setattr(write, "publish", lambda c, rid, f, s, cnt, stamp: published_ids.append(rid))

    roles.clear()
    rebuilt = worker.rebuild(all_months=True, connect=connector)
    assert roles == ["dashboard_writer", "source"]
    assert rebuilt[0]["run_id"] == src_id and rebuilt[0]["status"] == "published"
    assert published_ids == [src_id]

    def existing_start(c, rid, m, src):
        status = "published" if rid == src_id else "running"
        return {
            "run_id": rid, "month": m.strftime("%Y-%m"), "status": status,
            "running": status == "running", "pct": 100 if status == "published" else 5,
            "fase": "Selesai", "error": None, "result_available": status == "published",
        }

    published_ids.clear()
    monkeypatch.setattr(write, "start_run", existing_start)
    skipped = worker.rebuild(month=date(2026, 8, 1), force=False, connect=connector)
    assert skipped[0]["run_id"] == src_id and skipped[0]["status"] == "published"
    assert published_ids == []

    forced = worker.rebuild(month=date(2026, 8, 1), force=True, connect=connector)
    assert len(published_ids) == 1
    assert forced[0]["run_id"] == published_ids[0] and UUID(forced[0]["run_id"]) != UUID(src_id)


def test_worker_main_rebuild_cli_flags_and_dispatch(monkeypatch, capsys):
    calls = []

    def fake_rebuild(*, month=None, all_months=False, force=False, connect=None):
        calls.append((month, all_months, force))
        return [{"run_id": "00000000-0000-4000-8000-000000000041", "month": "2026-08", "status": "published"}]

    monkeypatch.setattr(worker, "rebuild", fake_rebuild)
    assert worker.main(["--rebuild", "--all-months"]) == 0
    assert worker.main(["--rebuild", "--month", "2026-08", "--force"]) == 0
    assert calls == [(None, True, False), (date(2026, 8, 1), False, True)]
    assert "Rebuild: 2026-08" in capsys.readouterr().out

    for bad_args in (
        ["--rebuild"],
        ["--rebuild", "--month", "2026-08", "--all-months"],
        ["--rebuild", "--month", "2026-08", "--run-id", "00000000-0000-4000-8000-000000000041"],
        ["--hubnet", "--month", "2026-08", "--force"],
        ["--serve", "--month", "2026-08"],
        ["--serve", "--poll-seconds", "0"],
        ["--hubnet"],
    ):
        with pytest.raises(SystemExit):
            worker.main(bad_args)


def test_write_start_run_promotes_queued_and_claim_next_queued(monkeypatch):
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor
    monkeypatch.setattr(db, "assert_lock", lambda c: None)

    run_id = "00000000-0000-4000-8000-000000000077"
    cursor.fetchall.return_value = [
        (run_id, date(2026, 8, 1), "hubnet", "queued", "Menunggu worker", 0, None, None),
    ]
    promoted = write.start_run(conn, run_id, date(2026, 8, 1), "hubnet")
    assert promoted["status"] == "running" and promoted["running"] is True and promoted["pct"] == 5
    assert "status='running'" in cursor.execute.call_args_list[-1].args[0]

    cursor.fetchall.return_value = []
    assert write.claim_next_queued(conn) is None

    cursor.fetchall.return_value = [(run_id, date(2026, 8, 1), "hubnet")]
    claimed = write.claim_next_queued(conn)
    assert claimed == {"run_id": run_id, "period_month": date(2026, 8, 1), "source": "hubnet"}
    assert "FOR UPDATE SKIP LOCKED" in cursor.execute.call_args_list[-1].args[0]


def test_worker_run_queued_once_claims_and_runs(monkeypatch):
    queued_id = "00000000-0000-4000-8000-000000000088"
    events = []
    monkeypatch.setattr(db, "acquire_lock", lambda c: "lock-1")
    monkeypatch.setattr(db, "release_lock", lambda c, n: None)
    monkeypatch.setattr(write, "recover_interrupted", lambda c: 0)
    monkeypatch.setattr(
        write, "claim_next_queued",
        lambda c: {"run_id": queued_id, "period_month": date(2026, 8, 1), "source": "hubnet"},
    )
    monkeypatch.setattr(ingest, "fetch_month", lambda m: [{"id": "1"}])
    monkeypatch.setattr(
        worker, "run",
        lambda month, loader, source="file", connect=None, run_id=None: (
            events.append((month, source, run_id, loader()))
            or {"run_id": run_id, "status": "published"}
        ),
    )

    out = worker.run_queued_once(connect=lambda role: MagicMock())
    assert out == {"run_id": queued_id, "status": "published"}
    assert events == [(date(2026, 8, 1), "hubnet", queued_id, [{"id": "1"}])]
