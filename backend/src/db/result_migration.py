"""Explicit, reversible migration and consolidation of identical MySQL results.

Schema changes are additive and explicit. Payload deletion is opt-in, backed up,
and performed under the same named lock as the ETL worker.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import decimal
import hashlib
import json
import math
import os
import subprocess
import sys
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from db import connection
from db import write


TABLES = {
    "flights": {
        "columns": ("row_no", "source_id", "source_ref_id", "airline_code", "flight_number",
                    "flight_date", "origin_code", "destination_code", "is_complete", "content_label",
                    "is_duplicate", "is_finding", "duplicate_group", "record_payload", "row_result"),
        "order": ("row_no",), "json": frozenset(("record_payload", "row_result")),
    },
    "nationality_entries": {
        "columns": ("row_no", "entry_no", "raw_code", "raw_pax", "mapped_code", "pax_value",
                    "spec_ok", "pax_present", "pax_notnum", "pax_negative"),
        "order": ("row_no", "entry_no"), "json": frozenset(),
    },
    "flags": {
        "columns": ("row_no", "flag_code"), "order": ("row_no", "flag_code"), "json": frozenset(),
    },
    "summaries": {
        "columns": ("summary_key", "scope", "airline_code", "summary_date", "payload"),
        "order": ("summary_key",), "json": frozenset(("payload",)),
    },
}
BACKUP_FORMAT = "airline-result-consolidation-backup-v1"
SUCCESS_STATUSES = frozenset(("published", "superseded"))
INCOMPLETE_IDENTITY = object()


class MigrationError(RuntimeError):
    """The database state does not satisfy the migration contract."""


def _rows(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _execute(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount


def _existing_columns(conn):
    return {row[0] for row in _rows(conn, """SELECT COLUMN_NAME FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='runs'""")}


def _existing_indexes(conn):
    return {row[0] for row in _rows(conn, """SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='runs'""")}


def _existing_constraints(conn):
    return {row[0] for row in _rows(conn, """SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS
        WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='runs'""")}


def migrate_schema(conn):
    """Apply additive, idempotent ALTERs. MySQL DDL has no rollback promise."""
    columns = _existing_columns(conn)
    if not columns:
        raise MigrationError("Tabel runs tidak ditemukan. Buat skema kosong dari db/schema.sql terlebih dahulu.")
    additions = (
        ("input_digest", "ADD COLUMN input_digest BINARY(32) NULL"),
        ("processing_digest", "ADD COLUMN processing_digest BINARY(32) NULL"),
        ("result_run_id", "ADD COLUMN result_run_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL"),
    )
    columns_added = []
    for name, clause in additions:
        if name not in columns:
            _execute(conn, f"ALTER TABLE runs {clause}")
            columns.add(name)
            columns_added.append(name)
    indexes = _existing_indexes(conn)
    if "ix_runs_result_run_id" not in indexes:
        _execute(conn, "ALTER TABLE runs ADD KEY ix_runs_result_run_id (result_run_id)")
    constraints = _existing_constraints(conn)
    if "ck_run_result_not_self" not in constraints:
        _execute(conn, """ALTER TABLE runs ADD CONSTRAINT ck_run_result_not_self
            CHECK (result_run_id IS NULL OR result_run_id <> run_id)""")
    if "fk_run_result_owner" not in constraints:
        _execute(conn, """ALTER TABLE runs ADD CONSTRAINT fk_run_result_owner
            FOREIGN KEY (result_run_id) REFERENCES runs (run_id)""")
    conn.commit()
    return {"columns_added": columns_added,
            "index": "ix_runs_result_run_id", "constraints": ["ck_run_result_not_self", "fk_run_result_owner"]}


def _assert_schema(conn):
    required = {"input_digest", "processing_digest", "result_run_id", "schema_version", "period_month", "status"}
    missing = required - _existing_columns(conn)
    if missing:
        raise MigrationError("Skema belum dimigrasi. Jalankan `python backend/src/migrate_results.py --migrate-schema --api-offline` terlebih dahulu.")


def _json_value(value):
    if isinstance(value, (str, bytes, bytearray)):
        if isinstance(value, (bytes, bytearray)):
            value = bytes(value).decode("utf-8")
        return json.loads(value)
    return value


def _typed(value):
    """Return a JSON-safe, type-preserving canonical value."""
    if value is None:
        return ["null"]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", str(value)]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise MigrationError("Nilai float tidak terbatas ditemukan di hasil tersimpan.")
        return ["float", value.hex()]
    if isinstance(value, decimal.Decimal):
        return ["decimal", str(value)]
    if isinstance(value, str):
        return ["str", value]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return ["bytes", base64.b64encode(bytes(value)).decode("ascii")]
    if isinstance(value, dt.datetime):
        return ["datetime", value.isoformat(timespec="microseconds")]
    if isinstance(value, dt.date):
        return ["date", value.isoformat()]
    if isinstance(value, dt.time):
        return ["time", value.isoformat(timespec="microseconds")]
    if isinstance(value, dict):
        pairs = sorted(value.items(), key=lambda item: str(item[0]))
        return ["object", [[_typed(key), _typed(item)] for key, item in pairs]]
    if isinstance(value, (list, tuple)):
        return ["array", [_typed(item) for item in value]]
    raise MigrationError(f"Tipe nilai MySQL tidak didukung: {type(value).__name__}.")


def _canonical_bytes(table, columns, row):
    values = []
    for column, value in zip(columns, row):
        if column in TABLES[table]["json"]:
            value = _json_value(value)
        values.append([column, _typed(value)])
    return json.dumps([table, values], ensure_ascii=False, separators=(",", ":"), sort_keys=False).encode("utf-8")


def _cursor(conn):
    try:
        return conn.cursor(buffered=False)
    except TypeError:
        return conn.cursor()


@contextmanager
def _iter_table(conn, table, run_id):
    config = TABLES[table]
    columns = config["columns"]
    order = config["order"]
    cur = _cursor(conn)
    try:
        cur.execute(f"SELECT {','.join(columns)} FROM {table} WHERE run_id=%s ORDER BY {','.join(order)}", (run_id,))
        yield cur, columns
    finally:
        cur.close()


def _counts_and_digest(conn, run_id):
    counts = {}
    digest = hashlib.sha256()
    for table, config in TABLES.items():
        count = 0
        with _iter_table(conn, table, run_id) as (cur, columns):
            while True:
                row = cur.fetchone()
                if row is None:
                    break
                digest.update(_canonical_bytes(table, columns, row))
                digest.update(b"\n")
                count += 1
        counts[table] = count
    return counts, digest.hexdigest()


def _rows_equal(conn, table, left_id, right_id):
    """Compare every typed stored field, including ordered child positions."""
    config = TABLES[table]
    columns = config["columns"]
    order = config["order"]
    select = ",".join(("run_id", *columns))
    sql = f"SELECT {select} FROM {table} WHERE run_id IN (%s,%s) ORDER BY {','.join(order)},run_id"
    cur = _cursor(conn)

    def drain():
        while True:
            try:
                if cur.fetchone() is None:
                    break
            except Exception:
                break

    try:
        cur.execute(sql, (left_id, right_id))
        last_key = None
        pair = {}
        while True:
            row = cur.fetchone()
            if row is None:
                return (not pair or (left_id in pair and right_id in pair
                        and _canonical_bytes(table, columns, pair[left_id])
                        == _canonical_bytes(table, columns, pair[right_id])))
            current_id, values = row[0], row[1:]
            key = tuple(values[columns.index(name)] for name in order)
            if key != last_key:
                if pair and (left_id not in pair or right_id not in pair
                             or _canonical_bytes(table, columns, pair[left_id])
                             != _canonical_bytes(table, columns, pair[right_id])):
                    drain()
                    return False
                pair = {}
                last_key = key
            pair[current_id] = values
            if len(pair) > 2:
                drain()
                return False
    except BaseException:
        # Connector/Python refuses to reuse the connection while an unbuffered
        # result is unread. Drain before propagating a canonicalization error.
        drain()
        raise
    finally:
        cur.close()


def _payloads_equal(conn, left_id, right_id, left_digest=None, right_digest=None):
    if left_digest is not None and right_digest is not None and left_digest != right_digest:
        return False
    return all(_rows_equal(conn, table, left_id, right_id) for table in TABLES)


def _run_rows(conn):
    rows = _rows(conn, """SELECT run_id,period_month,status,started_at,schema_version,result_run_id,
        input_digest,processing_digest,record_count FROM runs
        ORDER BY period_month,schema_version,started_at,run_id""")
    return {
        row[0]: {"run_id": row[0], "period_month": row[1], "status": row[2], "started_at": row[3],
                 "schema_version": row[4], "result_run_id": row[5], "input_digest": row[6],
                 "processing_digest": row[7], "record_count": int(row[8])}
        for row in rows
    }


def _table_count(conn, table, run_id):
    return int(_rows(conn, f"SELECT COUNT(*) FROM {table} WHERE run_id=%s", (run_id,))[0][0])


def _canonical_key(run):
    return (0 if run["status"] == "published" else 1, run["started_at"], str(run["run_id"]))


def _identity_pair(run):
    input_digest, processing_digest = run["input_digest"], run["processing_digest"]
    if input_digest is None and processing_digest is None:
        return None  # Legacy provenance is unknown. Never invent digest values.
    if input_digest is None or processing_digest is None:
        return INCOMPLETE_IDENTITY  # Retain incomplete provenance as an independent root.
    if isinstance(input_digest, memoryview):
        input_digest = input_digest.tobytes()
    if isinstance(processing_digest, memoryview):
        processing_digest = processing_digest.tobytes()
    input_digest = bytes(input_digest)
    processing_digest = bytes(processing_digest)
    if len(input_digest) != 32 or len(processing_digest) != 32:
        raise MigrationError(f"Fingerprint run tidak berukuran SHA-256: {run['run_id']}.")
    return input_digest, processing_digest


def _alias_root(run_id, runs):
    original = runs.get(run_id)
    if original is None:
        raise MigrationError(f"Run rujukan tidak ditemukan: {run_id}.")
    if original["status"] not in SUCCESS_STATUSES:
        raise MigrationError(f"Run referensi tidak berstatus hasil terbit: {run_id}.")
    period, schema_version = original["period_month"], original["schema_version"]
    seen = set()
    current = original
    while current["result_run_id"] is not None:
        current_id = current["run_id"]
        if current_id in seen:
            raise MigrationError(f"Siklus rujukan hasil ditemukan pada run {current_id}.")
        seen.add(current_id)
        next_id = current["result_run_id"]
        if next_id == current_id or next_id not in runs:
            raise MigrationError(f"Rujukan hasil run tidak sah: {current_id} -> {next_id}.")
        current = runs[next_id]
        if (current["period_month"] != period or current["schema_version"] != schema_version
                or current["status"] not in SUCCESS_STATUSES):
            raise MigrationError(f"Bulan, skema, atau status owner tidak cocok untuk run {current_id}.")
    root_id = current["run_id"]
    if root_id == run_id:
        raise MigrationError(f"Rujukan hasil run menunjuk dirinya sendiri: {run_id}.")
    return root_id


def _plan(conn):
    _assert_schema(conn)
    runs = _run_rows(conn)
    alias_roots = {}
    for run in runs.values():
        if run["result_run_id"] is None:
            continue
        root_id = _alias_root(run["run_id"], runs)
        alias_identity = _identity_pair(run)
        root_identity = _identity_pair(runs[root_id])
        if alias_identity is INCOMPLETE_IDENTITY:
            raise MigrationError(f"Fingerprint alias tidak lengkap: {run['run_id']}.")
        if alias_identity is not None and alias_identity != root_identity:
            raise MigrationError(
                f"Alias {run['run_id']} dan owner {root_id} memiliki fingerprint berbeda."
            )
        alias_roots[run["run_id"]] = root_id
        child_counts = {table: _table_count(conn, table, run["run_id"]) for table in TABLES}
        if any(child_counts.values()):
            raise MigrationError(f"Alias {run['run_id']} masih memiliki baris payload: {child_counts}.")

    candidates = [run for run in runs.values()
                  if run["result_run_id"] is None and run["status"] in SUCCESS_STATUSES]
    buckets = defaultdict(list)
    for run in candidates:
        buckets[(run["period_month"], run["schema_version"])].append(run)

    groups = []
    for (period, schema_version), period_runs in sorted(buckets.items(), key=lambda item: item[0]):
        fingerprints = defaultdict(list)
        details = {}
        for run in period_runs:
            counts, digest = _counts_and_digest(conn, run["run_id"])
            if counts["flights"] != run["record_count"]:
                raise MigrationError(
                    f"Run {run['run_id']} tidak lengkap: record_count={run['record_count']}, "
                    f"baris flights={counts['flights']}."
                )
            global_count = int(_rows(conn, """SELECT COUNT(*) FROM summaries
                WHERE run_id=%s AND scope='global'""", (run["run_id"],))[0][0])
            if global_count != 1:
                raise MigrationError(f"Run {run['run_id']} harus memiliki satu ringkasan global.")
            if not any(counts.values()):
                continue
            fingerprints[digest].append(run)
            details[run["run_id"]] = {"counts": counts, "digest": digest}
        for digest, same_hash_runs in fingerprints.items():
            if len(same_hash_runs) < 2:
                continue
            known = defaultdict(list)
            legacy = []
            for run in same_hash_runs:
                identity = _identity_pair(run)
                if identity is INCOMPLETE_IDENTITY:
                    continue
                if identity is None:
                    legacy.append(run)
                else:
                    known[identity].append(run)

            known_canonicals = []
            for identity_runs in known.values():
                ordered = sorted(identity_runs, key=_canonical_key)
                canonical = ordered[0]
                known_canonicals.append(canonical)
                duplicates = [candidate for candidate in ordered[1:]
                              if _payloads_equal(conn, canonical["run_id"], candidate["run_id"])]
                if duplicates:
                    groups.append({"period_month": period, "schema_version": schema_version,
                                   "canonical_run_id": canonical["run_id"],
                                   "canonical_status": canonical["status"],
                                   "digest": digest,
                                   "canonical_counts": details[canonical["run_id"]]["counts"],
                                   "duplicates": [{"run_id": candidate["run_id"],
                                                   "status": candidate["status"],
                                                   "counts": details[candidate["run_id"]]["counts"]}
                                                  for candidate in duplicates]})

            # Distinct known input/processing pairs each keep a reusable full
            # root even when their stored output happens to be identical.
            # Legacy copies can point to one known root, which keeps future
            # fingerprint lookups possible without inventing old provenance.
            if legacy:
                if known_canonicals:
                    canonical = min(known_canonicals, key=_canonical_key)
                else:
                    canonical = min(legacy, key=_canonical_key)
                duplicates = [candidate for candidate in legacy
                              if candidate["run_id"] != canonical["run_id"]
                              and _payloads_equal(conn, canonical["run_id"], candidate["run_id"])]
                if duplicates:
                    groups.append({"period_month": period, "schema_version": schema_version,
                                   "canonical_run_id": canonical["run_id"],
                                   "canonical_status": canonical["status"],
                                   "digest": digest,
                                   "canonical_counts": details[canonical["run_id"]]["counts"],
                                   "duplicates": [{"run_id": candidate["run_id"],
                                                   "status": candidate["status"],
                                                   "counts": details[candidate["run_id"]]["counts"]}
                                                  for candidate in duplicates]})
    duplicate_targets = {
        duplicate["run_id"]: group["canonical_run_id"]
        for group in groups for duplicate in group["duplicates"]
    }
    flatten = []
    for alias_id, root_id in alias_roots.items():
        final_root = duplicate_targets.get(root_id, root_id)
        previous = runs[alias_id]["result_run_id"]
        if previous != final_root:
            flatten.append({"run_id": alias_id, "from": previous, "to": final_root,
                            "owner_before": root_id})
    for group in groups:
        duplicate_ids = {item["run_id"] for item in group["duplicates"]}
        group["retarget_aliases"] = [item for item in flatten
                                     if item["owner_before"] in duplicate_ids]
    return {"flatten": flatten, "groups": groups}


def _encode_backup_value(value, is_json=False):
    if is_json:
        value = _json_value(value)
    return _typed(value)


def _restore_typed(value):
    kind = value[0]
    raw = value[1] if len(value) > 1 else None
    if kind == "null": return None
    if kind == "bool": return bool(raw)
    if kind == "int": return int(raw)
    if kind == "float": return float.fromhex(raw)
    if kind == "decimal": return decimal.Decimal(raw)
    if kind == "str": return raw
    if kind == "bytes": return base64.b64decode(raw)
    if kind == "date": return dt.date.fromisoformat(raw)
    if kind == "datetime": return dt.datetime.fromisoformat(raw)
    if kind == "time": return dt.time.fromisoformat(raw)
    if kind == "object":
        return {_restore_typed(pair[0]): _restore_typed(pair[1]) for pair in raw}
    if kind == "array":
        return [_restore_typed(item) for item in raw]
    raise MigrationError(f"Jenis nilai backup tidak didukung: {kind}.")


def _write_backup(conn, path, refs, deleted_run_ids):
    target = Path(path).expanduser().resolve()
    if target.exists():
        raise MigrationError(f"Berkas backup sudah ada; pilih nama baru: {target}")
    if not target.parent.is_dir():
        raise MigrationError(f"Folder backup tidak ditemukan: {target.parent}")
    header = {"format": BACKUP_FORMAT, "refs": refs}
    created = False
    try:
        with target.open("x", encoding="utf-8", newline="\n") as stream:
            created = True
            header_line = json.dumps(header, ensure_ascii=False, separators=(",", ":")) + "\n"
            digest = hashlib.sha256()
            digest.update(header_line.encode("utf-8"))
            stream.write(header_line)
            counts = {table: 0 for table in TABLES}
            for table, config in TABLES.items():
                if not deleted_run_ids:
                    continue
                columns = ("run_id", *config["columns"])
                sql = (f"SELECT {','.join(columns)} FROM {table} WHERE run_id IN ("
                       + ",".join(["%s"] * len(deleted_run_ids)) + ") ORDER BY run_id," + ",".join(config["order"]))
                cur = _cursor(conn)
                try:
                    cur.execute(sql, tuple(deleted_run_ids))
                    while True:
                        row = cur.fetchone()
                        if row is None:
                            break
                        encoded = [_typed(row[0])]
                        encoded.extend(_encode_backup_value(value, column in config["json"])
                                       for column, value in zip(config["columns"], row[1:]))
                        line = json.dumps({"table": table, "values": encoded},
                                          ensure_ascii=False, separators=(",", ":")) + "\n"
                        stream.write(line)
                        digest.update(line.encode("utf-8"))
                        counts[table] += 1
                finally:
                    cur.close()
            footer = {"end": True, "counts": counts, "sha256": digest.hexdigest()}
            stream.write(json.dumps(footer, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        _secure_backup_acl(target)
    except BaseException:
        if created:
            try:
                target.unlink()
            except OSError:
                pass
        raise
    return target


def _secure_backup_acl(path):
    """Restrict passenger-data backup access to the current user and SYSTEM."""
    if os.name != "nt":
        return
    who = subprocess.run(["whoami"], capture_output=True, text=True, check=False)
    principal = who.stdout.strip()
    if who.returncode != 0 or not principal:
        raise MigrationError("Tidak dapat menetapkan ACL privat untuk berkas backup.")
    secured = subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r", f"{principal}:(F)", "SYSTEM:(F)"],
        capture_output=True, text=True, check=False,
    )
    if secured.returncode != 0:
        raise MigrationError("ACL privat berkas backup gagal; perubahan database dibatalkan.")


def _restore_backup(conn, path):
    backup_path = Path(path)
    digest = hashlib.sha256()
    observed_counts = {table: 0 for table in TABLES}
    try:
        with backup_path.open("rb") as stream:
            header_line = stream.readline()
            header = json.loads(header_line)
            if header.get("format") != BACKUP_FORMAT:
                raise MigrationError("Format backup tidak dikenali.")
            digest.update(header_line)
            footer = None
            for line_number, line in enumerate(stream, 2):
                item = json.loads(line)
                if item.get("end") is True:
                    footer = item
                    if any(rest.strip() for rest in stream):
                        raise MigrationError("Ada data setelah penutup backup.")
                    break
                table = item.get("table")
                if table not in TABLES or len(item.get("values", ())) != 1 + len(TABLES[table]["columns"]):
                    raise MigrationError(f"Baris backup tidak sah: {line_number}.")
                digest.update(line)
                observed_counts[table] += 1
            if (footer is None or footer.get("counts") != observed_counts
                    or footer.get("sha256") != digest.hexdigest()):
                raise MigrationError("Backup belum lengkap atau pemeriksaan SHA-256 gagal.")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MigrationError("Berkas backup tidak dapat dibaca dengan lengkap.") from exc
    validated_header = header
    validated_footer = footer
    with backup_path.open("rb") as stream:
        second_header_line = stream.readline()
        second_header = json.loads(second_header_line)
        if second_header != validated_header:
            raise MigrationError("Header backup berubah saat restore; perubahan dibatalkan.")
        second_digest = hashlib.sha256()
        second_digest.update(second_header_line)
        second_counts = {table: 0 for table in TABLES}
        header = second_header
        refs = header.get("refs", [])
        current = {row[0]: row[1] for row in _rows(conn, "SELECT run_id,result_run_id FROM runs")}
        pending = {}
        for item in refs:
            run_id, previous, target = item["run_id"], item["previous"], item["target"]
            if run_id not in current:
                raise MigrationError(f"Run backup tidak ditemukan: {run_id}.")
            if current[run_id] == target:
                pending[run_id] = item
            elif current[run_id] == previous:
                continue  # This group was not applied before the interruption.
            else:
                raise MigrationError(f"Status rujukan berubah sejak backup untuk {run_id}; restore dibatalkan.")
        applied_ids = set(pending)
        for table in TABLES:
            if not applied_ids:
                break
            placeholders = ",".join(["%s"] * len(applied_ids))
            count = _rows(conn, f"SELECT COUNT(*) FROM {table} WHERE run_id IN ({placeholders})", tuple(applied_ids))[0][0]
            if count:
                raise MigrationError(f"Run yang akan dipulihkan sudah memiliki baris di {table}; restore dibatalkan.")
        inserted = {table: 0 for table in TABLES}
        current_table = None
        batch = []

        def flush(table, rows):
            if not table or not rows:
                return 0
            columns = ("run_id", *TABLES[table]["columns"])
            placeholders = ",".join(["%s"] * len(columns))
            sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})"
            with conn.cursor() as cur:
                cur.executemany(sql, rows)
            return len(rows)

        try:
            current_table = None
            footer_seen = False
            for line_number, line in enumerate(stream, 2):
                item = json.loads(line)
                if item.get("end") is True:
                    if (item != validated_footer or item.get("sha256") != second_digest.hexdigest()
                            or item.get("counts") != second_counts):
                        raise MigrationError("Backup berubah saat restore; tidak ada hasil yang disimpan.")
                    footer_seen = True
                    break
                second_digest.update(line)
                table = item.get("table")
                if table not in TABLES:
                    raise MigrationError(f"Tabel backup tidak dikenal pada baris {line_number}.")
                second_counts[table] += 1
                if current_table is not None and table != current_table:
                    inserted[current_table] += flush(current_table, batch)
                    batch = []
                current_table = table
                values = [_restore_typed(value) for value in item["values"]]
                if values[0] not in applied_ids:
                    continue
                config = TABLES[table]
                for position, column in enumerate(config["columns"], 1):
                    if column in config["json"]:
                        values[position] = json.dumps(values[position], ensure_ascii=False,
                                                      separators=(",", ":"), allow_nan=False)
                batch.append(tuple(values))
                if len(batch) >= 250:
                    inserted[current_table] += flush(current_table, batch)
                    batch = []
            if not footer_seen:
                raise MigrationError("Penutup backup hilang saat restore; tidak ada hasil yang disimpan.")
            inserted[current_table] += flush(current_table, batch)
            for item in pending.values():
                _execute(conn, "UPDATE runs SET result_run_id=%s WHERE run_id=%s",
                         (item["previous"], item["run_id"]))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return {"restored_runs": sorted(applied_ids), "rows": inserted,
            "backup_sha256": footer["sha256"]}


def consolidate(conn, backup_path, *, api_offline=False):
    """Back up and alias exact duplicates while the ETL named lock is held."""
    if not api_offline:
        raise MigrationError("Tandai --api-offline setelah layanan API dihentikan dan verifikasi API sebelum apply selesai.")
    _assert_schema(conn)
    with write.worker_lock(conn):
        plan = _plan(conn)
        duplicate_pairs = [(duplicate["run_id"], group["canonical_run_id"])
                           for group in plan["groups"] for duplicate in group["duplicates"]]
        ref_changes = [*plan["flatten"], *(
            {"run_id": duplicate_id, "from": None, "to": canonical_id}
            for duplicate_id, canonical_id in duplicate_pairs)]
        if not ref_changes:
            return {"plan": plan, "backup": None, "applied": False}
        refs = [{"run_id": item["run_id"], "previous": item["from"], "target": item["to"]}
                for item in ref_changes]
        delete_ids = sorted(run_id for run_id, _ in duplicate_pairs)
        backup = _write_backup(conn, backup_path, refs, delete_ids)
        conn.commit()  # End the planning snapshot before atomic DML transactions.
        flattened = 0
        dependent_ids = {item["run_id"] for group in plan["groups"]
                         for item in group["retarget_aliases"]}
        for item in plan["flatten"]:
            if item["run_id"] in dependent_ids:
                continue  # Retarget atomically with the root's payload deletion.
            conn.start_transaction()
            try:
                changed = _execute(conn, "UPDATE runs SET result_run_id=%s WHERE run_id=%s AND result_run_id=%s",
                                   (item["to"], item["run_id"], item["from"]))
                if changed != 1:
                    raise MigrationError(f"Rujukan alias berubah sebelum diratakan: {item['run_id']}.")
                conn.commit()
                flattened += 1
            except BaseException:
                conn.rollback()
                raise
        consolidated = 0
        for group in plan["groups"]:
            canonical_id = group["canonical_run_id"]
            duplicate_ids = [duplicate["run_id"] for duplicate in group["duplicates"]]
            conn.start_transaction()
            try:
                for duplicate_id in duplicate_ids:
                    if not _payloads_equal(conn, canonical_id, duplicate_id):
                        raise MigrationError(f"Hasil berubah sebelum konsolidasi: {duplicate_id}.")
                for item in group["retarget_aliases"]:
                    changed = _execute(conn, """UPDATE runs SET result_run_id=%s
                        WHERE run_id=%s AND result_run_id=%s""",
                        (item["to"], item["run_id"], item["from"]))
                    if changed != 1:
                        raise MigrationError(f"Rujukan alias berubah sebelum konsolidasi: {item['run_id']}.")
                for table in ("nationality_entries", "flags", "flights", "summaries"):
                    for duplicate_id in duplicate_ids:
                        _execute(conn, f"DELETE FROM {table} WHERE run_id=%s", (duplicate_id,))
                for duplicate_id in duplicate_ids:
                    changed = _execute(conn, """UPDATE runs SET result_run_id=%s
                        WHERE run_id=%s AND result_run_id IS NULL AND status IN ('published','superseded')""",
                        (canonical_id, duplicate_id))
                    if changed != 1:
                        raise MigrationError(f"Run berubah sebelum konsolidasi: {duplicate_id}.")
                conn.commit()
                consolidated += len(duplicate_ids)
                flattened += len(group["retarget_aliases"])
            except BaseException:
                conn.rollback()
                raise
        return {"plan": plan, "backup": str(backup), "applied": True,
                "flattened_aliases": flattened, "consolidated_runs": consolidated}


def migrate_schema_locked(conn, *, api_offline=False):
    if not api_offline:
        raise MigrationError("Tandai --api-offline setelah layanan API dihentikan sebelum ALTER.")
    with write.worker_lock(conn):
        return migrate_schema(conn)


def restore_backup_locked(conn, path, *, api_offline=False):
    if not api_offline:
        raise MigrationError("Tandai --api-offline setelah layanan API dihentikan sebelum restore.")
    with write.worker_lock(conn):
        return _restore_backup(conn, path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Migrasi dan konsolidasi hasil MySQL, tanpa penghapusan run.")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--migrate-schema", action="store_true", help="Tambah kolom ownership dan digest secara idempoten.")
    actions.add_argument("--apply", action="store_true", help="Terapkan konsolidasi setelah verifikasi penuh.")
    actions.add_argument("--restore-backup", metavar="JSONL", help="Pulihkan payload dan owner dari backup JSONL.")
    parser.add_argument("--backup", metavar="JSONL", help="File backup baru untuk --apply. File yang ada tidak ditimpa.")
    parser.add_argument("--api-offline", action="store_true", help="Konfirmasi layanan API sudah dihentikan.")
    args = parser.parse_args(argv)
    conn = None
    try:
        conn = connection.connect()
        if args.migrate_schema:
            result = migrate_schema_locked(conn, api_offline=args.api_offline)
            print(json.dumps({"schema_migration": result}, default=str, ensure_ascii=False, indent=2))
        elif args.restore_backup:
            result = restore_backup_locked(conn, args.restore_backup, api_offline=args.api_offline)
            print(json.dumps({"restore": result}, default=str, ensure_ascii=False, indent=2))
        elif args.apply:
            if not args.backup:
                raise MigrationError("--apply membutuhkan --backup dengan nama file baru.")
            result = consolidate(conn, args.backup, api_offline=args.api_offline)
            print(json.dumps(result, default=str, ensure_ascii=False, indent=2))
        else:
            _assert_schema(conn)
            print(json.dumps({"mode": "dry-run", "writes": False, "plan": _plan(conn)},
                             default=str, ensure_ascii=False, indent=2))
    except (MigrationError, OSError, ValueError) as exc:
        print(f"Gagal: {exc}", file=sys.stderr)
        return 2
    finally:
        if conn is not None:
            conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
