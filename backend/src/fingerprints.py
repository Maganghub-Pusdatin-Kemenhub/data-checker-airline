"""Content identities for parsed monthly input and ETL result logic.

The input digest ignores JSON object-key order and source whitespace. It keeps
array order, duplicates, field presence, value types, and all source fields.
The processing digest is deliberately conservative: a change to any listed
result-producing module or semantic input disables reuse.
"""

import hashlib
import importlib.metadata
import json
import platform
import sys
from pathlib import Path

import config
from domain import labels, nationalities, spec_rules
from ingest import file_loader

SRC_DIR = Path(__file__).resolve().parent
INPUT_FORMAT_VERSION = 1
PROCESSING_FORMAT_VERSION = 1

# Keep transport settings, URLs, ports, credentials, and scheduler settings out
# of this list. The source content is fingerprinted separately after parsing.
RESULT_CODE_FILES = (
    "worker.py",
    "fingerprints.py",
    "ingest/file_loader.py",
    "ingest/hubnet_client.py",
    "domain/spec_rules.py",
    "domain/labels.py",
    "domain/nationalities.py",
    "domain/findings.py",
    "domain/scorecard.py",
    "domain/insights.py",
    "pipeline/rows.py",
    "pipeline/reports.py",
    "db/write.py",
    "db/schema.sql",
)

RELEVANT_DISTRIBUTIONS = (
    "numpy",
    "pandas",
    "pycountry",
    "mysql-connector-python",
)


def _canonical_json_digest(value, domain):
    digest = hashlib.sha256()
    digest.update(domain)
    digest.update(b"\0")
    encoder = json.JSONEncoder(
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        # Match Python's default JSON decoder/encoder handling for parsed
        # values. No non-finite-number policy change is introduced here.
        allow_nan=True,
    )
    for part in encoder.iterencode(value):
        digest.update(part.encode("utf-8"))
    return digest.digest()


def input_digest(parsed_input):
    """Return SHA-256 of the complete parsed JSON value as 32 bytes."""
    return _canonical_json_digest(
        parsed_input, f"airline-input-json-v{INPUT_FORMAT_VERSION}".encode("ascii")
    )


def processing_manifest():
    """Return explicit result-affecting code, runtime, and semantic inputs."""
    modules = {}
    for relative in RESULT_CODE_FILES:
        path = SRC_DIR / relative
        content = path.read_bytes()
        modules[relative] = hashlib.sha256(content).hexdigest()

    distributions = {
        name: importlib.metadata.version(name)
        for name in RELEVANT_DISTRIBUTIONS
    }
    semantic = {
        "schema_version": config.SCHEMA_VERSI,
        "source_columns": file_loader.KOLOM,
        "required_columns": file_loader.WAJIB,
        "optional_columns": file_loader.OPSIONAL,
        "source_renames": file_loader.RENAME,
        "numeric_columns": file_loader.NUM_COLS,
        "duplicate_key": labels.KEY,
        "flag_families": {
            "missing": spec_rules.MISS_FLAGS,
            "format": spec_rules.FORMAT_FLAGS,
            "warning": spec_rules.WARN_FLAGS,
        },
        "nationality_manual_mapping": nationalities.PATCH,
    }
    return {
        "format_version": PROCESSING_FORMAT_VERSION,
        "python": {
            "implementation": platform.python_implementation(),
            "version": list(sys.version_info[:3]),
        },
        "dependencies": distributions,
        "modules": modules,
        "semantic": semantic,
    }


def processing_digest():
    """Return SHA-256 of the ETL result logic and relevant runtime inputs."""
    return _canonical_json_digest(
        processing_manifest(),
        f"airline-processing-v{PROCESSING_FORMAT_VERSION}".encode("ascii"),
    )
