import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import sys
from typing import Any

from checker import labels, nationalities, spec_rules
import config
from ingest import file_loader

# --- CONSTANTS ---

SRC_DIR = Path(__file__).resolve().parent
INPUT_FORMAT_VERSION = 1
PROCESSING_FORMAT_VERSION = 1

# Touch any file here and processing_digest changes, forcing a fresh check instead of reusing old results.
RESULT_CODE_FILES = (
    "worker.py",
    "fingerprints.py",
    "ingest/file_loader.py",
    "ingest/hubnet_client.py",
    "checker/spec_rules.py",
    "checker/labels.py",
    "checker/nationalities.py",
    "checker/findings.py",
    "checker/scorecard.py",
    "checker/insights.py",
    "checker/rows.py",
    "checker/reports.py",
    "store/write.py",
    "store/sql/legacy/single_db.sql",
)

RELEVANT_DISTRIBUTIONS = ("numpy", "pandas", "pycountry", "mysql-connector-python")


# --- DIGEST & MANIFEST ---

# Function to stream-hash any JSON-serializable structure with a domain prefix, because digests avoid huge temp strings
def _canonical_json_digest(value: object, domain: bytes) -> bytes:
    digest = hashlib.sha256()
    digest.update(domain)
    digest.update(b"\0")  # separate domain tag from canonical JSON payload
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=True)
    for part in encoder.iterencode(value):
        digest.update(part.encode("utf-8"))
    return digest.digest()


# Function to hash normalized source input records, because identical inputs qualify for result reuse
def input_digest(parsed_input: object) -> bytes:
    return _canonical_json_digest(parsed_input, f"airline-input-json-v{INPUT_FORMAT_VERSION}".encode("ascii"))


# Function to collect hashes of runtime code, dependencies, and rule tables, because any logic shift alters output
def processing_manifest() -> dict[str, Any]:
    modules = {
        relative: hashlib.sha256((SRC_DIR / relative).read_bytes()).hexdigest()
        for relative in RESULT_CODE_FILES
    }
    distributions = {name: importlib.metadata.version(name) for name in RELEVANT_DISTRIBUTIONS}
    semantic = {
        "schema_version": config.SCHEMA_VERSION,
        "source_columns": file_loader.CONTRACT_COLS,
        "required_columns": file_loader.REQUIRED_COLS,
        "optional_columns": file_loader.OPTIONAL_COLS,
        "source_renames": file_loader.FIELD_ALIASES,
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
        "python": {"implementation": platform.python_implementation(), "version": list(sys.version_info[:3])},
        "dependencies": distributions,
        "modules": modules,
        "semantic": semantic,
    }


# Function to compute the 32-byte digest of processing_manifest, because stored runs match exact rule versions
def processing_digest() -> bytes:
    return _canonical_json_digest(processing_manifest(), f"airline-processing-v{PROCESSING_FORMAT_VERSION}".encode("ascii"))
