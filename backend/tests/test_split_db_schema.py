"""Moving source ownership must preserve every processed value and version order."""

from datetime import date, datetime, timezone
from pathlib import Path

from store import build as build_store, write
from checker import reports, rows


def test_db2_payloads_preserve_results_without_serializing_source(monkeypatch, make_frame):
    checked = rows.build(make_frame())
    report = reports.build(checked)
    serialize = write.as_json
    def reject_source_copy(value):
        if isinstance(value, dict) and "PASSENGER_DETAIL" in value and "FLT_NUMBER" in value:
            raise AssertionError("Builder serialized a source document for DB2")
        return serialize(value)
    monkeypatch.setattr(write, "as_json", reject_source_copy)
    flights, summaries = write.payloads(checked, report, "source-version")
    assert len(flights) == len(checked.frame)
    assert len(summaries) >= 1


def test_coalescing_uses_intake_order_even_if_clock_moves_backwards():
    older = build_store.SourceRun("old", date(2026, 8, 1), "hubnet", "completed",
                                  datetime(2026, 11, 17, 12, tzinfo=timezone.utc),
                                  datetime(2026, 11, 17, 12, 1, tzinfo=timezone.utc), 1, 10)
    newer = build_store.SourceRun("new", date(2026, 8, 1), "hubnet", "completed",
                                  datetime(2026, 11, 17, 11, tzinfo=timezone.utc),
                                  datetime(2026, 11, 17, 11, 1, tzinfo=timezone.utc), 1, 11)
    assert build_store._choose_candidate((older, newer), {}) is newer


def test_stage2_dashboard_schema_omits_source_payload_and_detail_tables():
    schemas = Path(__file__).resolve().parents[1] / "src" / "store" / "sql"
    text = "\n".join(
        line for line in (schemas / "split" / "db2_dashboard.sql").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("--")
    )
    statements = [stmt.strip() for stmt in text.split(";") if stmt.strip()]
    assert len(statements) == 3
    assert [stmt.split()[2] for stmt in statements] == ["runs", "flights", "summaries"]
    joined = "\n".join(statements)
    for omitted in ("record_payload", "nationality_entries", "flags", "input_digest", "processing_digest", "result_run_id"):
        assert omitted not in joined
