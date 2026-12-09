"""Split-DB schema and payload isolation checks."""

from pathlib import Path

from checker import reports, rules


def test_db2_payloads_preserve_results_without_serializing_source(monkeypatch, make_frame):
    checked = rules.build(make_frame())
    report = reports.build(checked)
    serialize = reports.as_json

    def reject_source_copy(value):
        if isinstance(value, dict) and "PASSENGER_DETAIL" in value and "FLT_NUMBER" in value:
            raise AssertionError("Payload serializer leaked a source document for DB2")
        return serialize(value)

    monkeypatch.setattr(reports, "as_json", reject_source_copy)
    flights, summaries = reports.build_payloads(checked, report, "source-version")
    assert len(flights) == len(checked.frame)
    assert len(summaries) >= 1


def test_stage1_source_schema_omits_delivery_replay_columns():
    schemas = Path(__file__).resolve().parents[1] / "src" / "store" / "sql" / "split"
    assert not (schemas / "db2_builder.sql").exists()
    text = (schemas / "db1_source.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE source_runs" in text
    assert "CREATE TABLE source_records" in text
    assert "delivered_at" not in text
    assert "delivery_metadata" not in text
    assert "payload_deleted_at" in text
    assert "replaced_by_run_id" in text


def test_stage2_dashboard_schema_omits_source_payload_and_detail_tables():
    schemas = Path(__file__).resolve().parents[1] / "src" / "store" / "sql"
    text = "\n".join(
        line for line in (schemas / "split" / "db2_dashboard.sql").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("--")
    )
    statements = [stmt.strip() for stmt in text.split(";") if stmt.strip()]
    assert len(statements) == 4
    assert [stmt.split()[2] for stmt in statements] == ["runs", "flights", "summaries", "user_logs"]
    joined = "\n".join(statements)
    for omitted in ("record_payload", "nationality_entries", "flags", "input_digest", "processing_digest", "result_run_id"):
        assert omitted not in joined
