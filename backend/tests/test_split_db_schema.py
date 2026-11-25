"""Moving source ownership must preserve every processed value and version order."""

from datetime import date, datetime, timezone
from pathlib import Path

import builder
from store import write
from checker import reports, rows


def test_db2_payloads_preserve_results_without_serializing_source(monkeypatch, make_frame):
    checked = rows.build(make_frame())
    report = reports.build(checked)
    legacy = write.payloads(checked, report, "source-version")
    serialize = write.as_json
    def reject_second_source_copy(value):
        if isinstance(value, dict) and "PASSENGER_DETAIL" in value and "FLT_NUMBER" in value:
            raise AssertionError("Builder serialized a second source document for DB2")
        return serialize(value)
    monkeypatch.setattr(write, "as_json", reject_second_source_copy)
    dashboard = write.payloads(checked, report, "source-version", include_source=False,
                               include_detail_tables=False)
    assert dashboard[1] == []
    assert dashboard[2] == []
    assert dashboard[3] == legacy[3]
    assert len(dashboard[0]) == len(legacy[0])
    for before, after in zip(legacy[0], dashboard[0]):
        assert after == before[:14] + before[15:]


def test_coalescing_uses_intake_order_even_if_clock_moves_backwards():
    older = builder.SourceRun("old", date(2026, 8, 1), "hubnet", "completed",
                              datetime(2026, 11, 17, 12, tzinfo=timezone.utc),
                              datetime(2026, 11, 17, 12, 1, tzinfo=timezone.utc), 1, 10)
    newer = builder.SourceRun("new", date(2026, 8, 1), "hubnet", "completed",
                              datetime(2026, 11, 17, 11, tzinfo=timezone.utc),
                              datetime(2026, 11, 17, 11, 1, tzinfo=timezone.utc), 1, 11)
    assert builder._choose_candidate((older, newer), {}) is newer


def test_stage2_dashboard_schema_omits_source_payload_and_detail_tables():
    schemas = Path(__file__).resolve().parents[1] / "src" / "store" / "sql"
    def statements(name):
        text = "\n".join(
            line for line in (schemas / name).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("--")
        )
        return [stmt.strip() for stmt in text.split(";") if stmt.strip()]
    baseline = statements("legacy/single_db.sql")
    assert len(baseline) == 5
    expected = [
        stmt.replace("\n    record_payload JSON NOT NULL,", "")
        for stmt in baseline
        if not stmt.startswith(("CREATE TABLE nationality_entries", "CREATE TABLE flags"))
    ]
    assert statements("split/db2_dashboard.sql") == expected
