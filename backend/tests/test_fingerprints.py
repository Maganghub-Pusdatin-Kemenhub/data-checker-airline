import json

import config
import fingerprints
from checker import nationalities


def test_input_digest_ignores_object_order_and_json_whitespace():
    first = json.loads('[ { "b": 2, "a": {"y": true, "x": null} } ]')
    reordered = json.loads('[{"a":{"x":null,"y":true},"b":2}]')
    assert fingerprints.input_digest(first) == fingerprints.input_digest(reordered)


def test_input_digest_preserves_record_and_nested_array_order_and_duplicates():
    one = {"id": "same", "detail": [{"code": "ID"}, {"code": "SG"}]}
    two = {"id": "same", "detail": [{"code": "SG"}, {"code": "ID"}]}
    assert fingerprints.input_digest([one, two]) != fingerprints.input_digest([two, one])
    assert fingerprints.input_digest([one]) != fingerprints.input_digest([one, one])
    assert fingerprints.input_digest(one) != fingerprints.input_digest({**one, "detail": list(reversed(one["detail"]))})


def test_input_digest_preserves_types_missing_keys_and_all_fields():
    base = {"id": "f1", "value": 1}
    assert fingerprints.input_digest(base) != fingerprints.input_digest({"id": "f1", "value": "1"})
    assert fingerprints.input_digest(base) != fingerprints.input_digest({"id": "f1", "value": 1.0})
    assert fingerprints.input_digest({"id": "f1"}) != fingerprints.input_digest({"id": "f1", "value": None})
    assert fingerprints.input_digest(base) != fingerprints.input_digest({**base, "unused_source_field": "kept"})


def test_processing_digest_is_stable_32_byte_sha256():
    digest = fingerprints.processing_digest()
    assert len(digest) == 32
    assert fingerprints.processing_digest() == digest


def test_processing_digest_includes_schema_and_manual_country_mapping(monkeypatch):
    original = fingerprints.processing_digest()
    monkeypatch.setattr(config, "SCHEMA_VERSION", config.SCHEMA_VERSION + 1)
    assert fingerprints.processing_digest() != original

    monkeypatch.setattr(config, "SCHEMA_VERSION", config.SCHEMA_VERSION - 1)
    patch = dict(nationalities.PATCH)
    monkeypatch.setattr(nationalities, "PATCH", {**patch, "EXAMPLE COUNTRY": "EX"})
    assert fingerprints.processing_digest() != original


def test_processing_digest_excludes_transport_configuration(monkeypatch):
    original = fingerprints.processing_digest()
    monkeypatch.setattr(config, "HUBNET_BASE_URL", "https://different.invalid")
    monkeypatch.setattr(config, "HUBNET_USER", "different-user")
    monkeypatch.setattr(config, "HUBNET_PASS", "different-password")
    monkeypatch.setattr(config, "ETL_BASE_URL", "http://different.invalid:9999")
    monkeypatch.setattr(config, "ETL_CONTROL_TOKEN", "different-test-token")
    monkeypatch.setattr(config, "ETL_LISTEN_PORT", 12345)
    monkeypatch.setattr(config, "SIMULATION_MODE", not config.SIMULATION_MODE)
    monkeypatch.setattr(config, "ETL_RUN_TIMEOUT_SECONDS", config.ETL_RUN_TIMEOUT_SECONDS + 1)
    assert fingerprints.processing_digest() == original
