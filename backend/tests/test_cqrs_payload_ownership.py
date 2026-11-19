"""Moving source ownership must preserve every processed value and version order."""

from datetime import date, datetime, timezone
from pathlib import Path

import builder
from db import write
from pipeline import reports, rows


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
    dashboard = write.payloads(checked, report, "source-version", include_source=False)
    assert dashboard[1:] == legacy[1:]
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


def test_stage1_dashboard_schema_has_only_the_source_ownership_change():
    schemas = Path(__file__).resolve().parents[1] / "src" / "db"
    def content(name):
        return [line for line in (schemas / name).read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("--")]
    baseline = content("schema.sql")
    assert baseline.count("    record_payload JSON NOT NULL,") == 1
    expected = [line for line in baseline if line != "    record_payload JSON NOT NULL,"]
    assert content("dashboard_schema.sql") == expected
