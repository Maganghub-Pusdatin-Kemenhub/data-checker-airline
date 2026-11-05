from datetime import date, datetime

import pytest

from db import read
from db import result_migration as migration


class MigrationCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def close(self):
        pass

    def execute(self, sql, params=()):
        normalized = " ".join(sql.split())
        self.rows = []
        self.rowcount = 0
        if "information_schema.COLUMNS" in sql:
            self.rows = [(name,) for name in sorted(self.conn.columns)]
        elif "information_schema.STATISTICS" in sql:
            self.rows = [(name,) for name in sorted(self.conn.indexes)]
        elif "information_schema.TABLE_CONSTRAINTS" in sql:
            self.rows = [(name,) for name in sorted(self.conn.constraints)]
        elif "ALTER TABLE runs" in normalized:
            words = normalized.split()
            if "ADD COLUMN" in normalized:
                self.conn.columns.add(words[words.index("COLUMN") + 1])
            elif "ADD KEY" in normalized:
                self.conn.indexes.add(words[words.index("KEY") + 1])
            elif "ADD CONSTRAINT" in normalized:
                self.conn.constraints.add(words[words.index("CONSTRAINT") + 1])
            self.conn.ddl.append(normalized)
        elif normalized.startswith("SELECT run_id,period_month,status,started_at,schema_version,result_run_id,"):
            self.rows = [tuple(run[key] for key in (
                "run_id", "period_month", "status", "started_at", "schema_version",
                "result_run_id", "input_digest", "processing_digest", "record_count"))
                for run in self.conn.runs.values()]
        elif normalized.startswith("SELECT COUNT(*) FROM "):
            table = normalized.split("FROM ", 1)[1].split()[0]
            run_id = params[0]
            self.rows = [(len(self.conn.payloads[table].get(run_id, [])),)]
        elif normalized.startswith("SELECT run_id,") and " WHERE run_id IN (%s,%s)" in normalized:
            table = normalized.split(" FROM ", 1)[1].split()[0]
            left, right = params
            columns = normalized.split("SELECT ", 1)[1].split(" FROM", 1)[0].split(",")[1:]
            values = []
            for run_id in (left, right):
                for record in self.conn.payloads[table].get(run_id, []):
                    values.append((run_id, *(record[column] for column in columns)))
            order = migration.TABLES[table]["order"]
            values.sort(key=lambda row: (tuple(row[1 + columns.index(key)] for key in order), row[0]))
            self.rows = values
        elif normalized.startswith("SELECT ") and " WHERE run_id=%s ORDER BY " in normalized:
            selection, rest = normalized.split(" FROM ", 1)
            table = rest.split()[0]
            columns = selection.replace("SELECT ", "", 1).split(",")
            self.rows = [tuple(record[column] for column in columns)
                         for record in self.conn.payloads[table].get(params[0], [])]
            self.rows.sort(key=lambda row: tuple(row[columns.index(key)] for key in migration.TABLES[table]["order"]))
        else:
            raise AssertionError(f"Unhandled test SQL: {normalized}")
        return self

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        rows, self.rows = self.rows, []
        return rows


class MigrationConn:
    def __init__(self, runs=None, payloads=None):
        self.columns = {"run_id", "period_month", "status", "schema_version"}
        self.indexes = set()
        self.constraints = set()
        self.ddl = []
        self.runs = runs or {}
        self.payloads = payloads or {table: {} for table in migration.TABLES}

    def cursor(self, **_):
        return MigrationCursor(self)

    def commit(self):
        pass


def _run(run_id, status, started_at, result_run_id=None, input_digest=None, processing_digest=None):
    return {
        "run_id": run_id, "period_month": date(2026, 8, 1), "status": status,
        "started_at": started_at, "schema_version": 5, "result_run_id": result_run_id,
        "input_digest": input_digest, "processing_digest": processing_digest, "record_count": 1,
    }


def _payload(run_id, marker, json_object=None):
    return {
        "flights": [{
            "run_id": run_id, "row_no": 1, "source_id": "src", "source_ref_id": None,
            "airline_code": "ZX", "flight_number": "ZX1", "flight_date": date(2026, 8, 1),
            "origin_code": "CGK", "destination_code": "SUB", "is_complete": 1,
            "content_label": "Valid", "is_duplicate": 0, "is_finding": 0,
            "duplicate_group": None, "record_payload": json_object or {"id": marker, "v": 1},
            "row_result": {"flag": False, "marker": marker},
        }],
        "nationality_entries": [{
            "run_id": run_id, "row_no": 1, "entry_no": 1, "raw_code": "ID", "raw_pax": "10",
            "mapped_code": "ID", "pax_value": 10.0, "spec_ok": 1, "pax_present": 1,
            "pax_notnum": 0, "pax_negative": 0,
        }],
        "flags": [{"run_id": run_id, "row_no": 1, "flag_code": "MISS_DEST" if marker == "changed" else "WARN_PCF_ZERO"}],
        "summaries": [{
            "run_id": run_id, "summary_key": "global", "scope": "global", "airline_code": None,
            "summary_date": None, "payload": {"totals": [1, True]},
        }],
    }


def _payloads_for(run_ids, marker="same"):
    payloads = {table: {} for table in migration.TABLES}
    for run_id in run_ids:
        for table, rows in _payload(run_id, marker).items():
            payloads[table][run_id] = rows
    return payloads


def test_schema_upgrade_is_additive_and_idempotent():
    conn = MigrationConn()
    first = migration.migrate_schema(conn)
    ddl_count = len(conn.ddl)
    second = migration.migrate_schema(conn)

    assert first["columns_added"] == ["input_digest", "processing_digest", "result_run_id"]
    assert second["columns_added"] == []
    assert len(conn.ddl) == ddl_count
    assert {"input_digest", "processing_digest", "result_run_id"} <= conn.columns
    assert "fk_run_result_owner" in conn.constraints


def test_dry_run_requires_full_typed_payload_match_and_prefers_published_owner():
    published = "00000000-0000-4000-8000-000000000001"
    old_copy = "00000000-0000-4000-8000-000000000002"
    changed_copy = "00000000-0000-4000-8000-000000000003"
    runs = {
        published: _run(published, "published", datetime(2026, 10, 3)),
        old_copy: _run(old_copy, "superseded", datetime(2026, 10, 1)),
        changed_copy: _run(changed_copy, "superseded", datetime(2026, 10, 2)),
    }
    payloads = {table: {} for table in migration.TABLES}
    payloads["flights"][published] = _payload(published, "same")["flights"]
    payloads["flights"][old_copy] = _payload(old_copy, "same", {"b": True, "a": 1})["flights"]
    payloads["flights"][published][0]["record_payload"] = {"a": 1, "b": True}
    payloads["flights"][old_copy][0]["record_payload"] = {"a": 1, "b": True}
    payloads["flights"][changed_copy] = _payload(changed_copy, "changed")["flights"]
    for table in ("nationality_entries", "flags", "summaries"):
        payloads[table][published] = _payload(published, "same")[table]
        payloads[table][old_copy] = _payload(old_copy, "same")[table]
        payloads[table][changed_copy] = _payload(changed_copy, "changed")[table]

    conn = MigrationConn(runs, payloads)
    conn.columns.update({"input_digest", "processing_digest", "result_run_id"})
    plan = migration._plan(conn)

    assert len(plan["groups"]) == 1
    assert plan["groups"][0]["canonical_run_id"] == published
    assert [row["run_id"] for row in plan["groups"][0]["duplicates"]] == [old_copy]
    assert plan["groups"][0]["canonical_counts"]["flights"] == 1


@pytest.mark.parametrize("damage", ["record_count", "global_summary"])
def test_dry_run_rejects_incomplete_owners_before_considering_equivalence(damage):
    run_id = "00000000-0000-4000-8000-000000000041"
    runs = {run_id: _run(run_id, "published", datetime(2026, 10, 1))}
    payloads = {table: {} for table in migration.TABLES}
    for table, rows in _payload(run_id, "ok").items():
        payloads[table][run_id] = rows
    if damage == "record_count":
        runs[run_id]["record_count"] = 2
    else:
        payloads["summaries"][run_id] = []
    conn = MigrationConn(runs, payloads)
    conn.columns.update({"input_digest", "processing_digest", "result_run_id"})

    with pytest.raises(migration.MigrationError):
        migration._plan(conn)


def test_fingerprinted_root_beats_published_legacy_copy():
    legacy = "00000000-0000-4000-8000-000000000051"
    known = "00000000-0000-4000-8000-000000000052"
    identity = (b"i" * 32, b"p" * 32)
    runs = {
        legacy: _run(legacy, "published", datetime(2026, 10, 1)),
        known: _run(known, "superseded", datetime(2026, 10, 2),
                    input_digest=identity[0], processing_digest=identity[1]),
    }
    conn = MigrationConn(runs, _payloads_for((legacy, known)))
    conn.columns.update({"input_digest", "processing_digest", "result_run_id"})

    plan = migration._plan(conn)

    assert len(plan["groups"]) == 1
    assert plan["groups"][0]["canonical_run_id"] == known
    assert [row["run_id"] for row in plan["groups"][0]["duplicates"]] == [legacy]


def test_distinct_known_identities_keep_separate_full_roots():
    first = "00000000-0000-4000-8000-000000000061"
    second = "00000000-0000-4000-8000-000000000062"
    first_identity = (b"a" * 32, b"p" * 32)
    second_identity = (b"b" * 32, b"p" * 32)
    runs = {
        first: _run(first, "published", datetime(2026, 10, 1),
                    input_digest=first_identity[0], processing_digest=first_identity[1]),
        second: _run(second, "superseded", datetime(2026, 10, 2),
                     input_digest=second_identity[0], processing_digest=second_identity[1]),
    }
    conn = MigrationConn(runs, _payloads_for((first, second)))
    conn.columns.update({"input_digest", "processing_digest", "result_run_id"})

    plan = migration._plan(conn)

    assert plan["groups"] == []
    assert {run_id for run_id, run in runs.items() if run["result_run_id"] is None} == {first, second}


def test_legacy_copies_attach_to_one_known_root_without_merging_known_pairs():
    legacy = "00000000-0000-4000-8000-000000000071"
    first = "00000000-0000-4000-8000-000000000072"
    second = "00000000-0000-4000-8000-000000000073"
    runs = {
        legacy: _run(legacy, "published", datetime(2026, 10, 1)),
        first: _run(first, "superseded", datetime(2026, 10, 2),
                    input_digest=b"a" * 32, processing_digest=b"p" * 32),
        second: _run(second, "superseded", datetime(2026, 10, 3),
                     input_digest=b"b" * 32, processing_digest=b"p" * 32),
    }
    conn = MigrationConn(runs, _payloads_for((legacy, first, second)))
    conn.columns.update({"input_digest", "processing_digest", "result_run_id"})

    plan = migration._plan(conn)

    assert len(plan["groups"]) == 1
    assert plan["groups"][0]["canonical_run_id"] == first
    assert [row["run_id"] for row in plan["groups"][0]["duplicates"]] == [legacy]
    assert second not in {row["run_id"] for row in plan["groups"][0]["duplicates"]}


def test_fingerprinted_alias_cannot_resolve_to_unknown_or_different_identity():
    root = "00000000-0000-4000-8000-000000000081"
    alias = "00000000-0000-4000-8000-000000000082"
    runs = {
        root: _run(root, "superseded", datetime(2026, 10, 1)),
        alias: _run(alias, "published", datetime(2026, 10, 2), root,
                    input_digest=b"i" * 32, processing_digest=b"p" * 32),
    }
    conn = MigrationConn(runs, {table: {} for table in migration.TABLES})
    conn.columns.update({"input_digest", "processing_digest", "result_run_id"})

    with pytest.raises(migration.MigrationError, match="fingerprint berbeda"):
        migration._plan(conn)


def test_typed_json_canonicalization_ignores_object_order_but_keeps_json_types():
    columns = ("payload",)
    left = migration._canonical_bytes("summaries", columns, ('{"b":true,"a":1}',))
    reordered = migration._canonical_bytes("summaries", columns, ('{"a":1,"b":true}',))
    number_vs_boolean = migration._canonical_bytes("summaries", columns, ('{"a":true,"b":1}',))

    assert left == reordered
    assert left != number_vs_boolean
    assert migration._typed(True) != migration._typed(1)


def test_full_compare_drains_unbuffered_mysql_cursor_after_mismatch(monkeypatch):
    left = "00000000-0000-4000-8000-000000000031"
    right = "00000000-0000-4000-8000-000000000032"
    left_rows = _payload(left, "left")["flights"]
    right_rows = _payload(right, "right")["flights"]
    second_left = {**left_rows[0], "row_no": 2}
    second_right = {**right_rows[0], "row_no": 2}
    rows = [
        (left, *(row[column] for column in migration.TABLES["flights"]["columns"]))
        for row in (left_rows[0], second_left)
    ] + [
        (right, *(row[column] for column in migration.TABLES["flights"]["columns"]))
        for row in (right_rows[0], second_right)
    ]
    rows.sort(key=lambda row: (row[1], row[0]))

    class UnbufferedCursor:
        def __init__(self):
            self.remaining = list(rows)
        def execute(self, *_): pass
        def fetchone(self): return self.remaining.pop(0) if self.remaining else None
        def close(self):
            assert not self.remaining, "unbuffered result was closed before it was drained"

    cursor = UnbufferedCursor()
    monkeypatch.setattr(migration, "_cursor", lambda conn: cursor)

    assert migration._rows_equal(object(), "flights", left, right) is False
    assert cursor.remaining == []


def test_alias_chain_resolves_to_direct_root_and_cycle_is_rejected():
    root = "00000000-0000-4000-8000-000000000001"
    middle = "00000000-0000-4000-8000-000000000002"
    leaf = "00000000-0000-4000-8000-000000000003"
    runs = {
        root: _run(root, "superseded", datetime(2026, 10, 1)),
        middle: _run(middle, "superseded", datetime(2026, 10, 2), root),
        leaf: _run(leaf, "published", datetime(2026, 10, 3), middle),
    }
    assert migration._alias_root(leaf, runs) == root
    runs[root]["result_run_id"] = leaf
    with pytest.raises(migration.MigrationError, match="Siklus"):
        migration._alias_root(leaf, runs)


def test_consolidating_owner_retargets_all_existing_aliases_to_new_root():
    canonical = "00000000-0000-4000-8000-000000000021"
    duplicate = "00000000-0000-4000-8000-000000000022"
    alias = "00000000-0000-4000-8000-000000000023"
    runs = {
        canonical: _run(canonical, "published", datetime(2026, 10, 3)),
        duplicate: _run(duplicate, "superseded", datetime(2026, 10, 1)),
        alias: _run(alias, "superseded", datetime(2026, 10, 4), duplicate),
    }
    payloads = {table: {} for table in migration.TABLES}
    for table, rows in _payload(canonical, "same").items():
        payloads[table][canonical] = rows
        payloads[table][duplicate] = _payload(duplicate, "same")[table]
    conn = MigrationConn(runs, payloads)
    conn.columns.update({"input_digest", "processing_digest", "result_run_id"})

    plan = migration._plan(conn)

    assert plan["flatten"] == [{
        "run_id": alias, "from": duplicate, "to": canonical, "owner_before": duplicate,
    }]
    assert plan["groups"][0]["retarget_aliases"] == plan["flatten"]


class ReadCursor:
    def __init__(self, responses):
        self.responses = responses
        self.executed = []

    def __enter__(self): return self
    def __exit__(self, *_): return False
    def execute(self, sql, params=()): self.executed.append((sql, params))
    def fetchone(self): return self.responses.pop(0)
    def fetchall(self):
        return [("global", '{"run_id":"00000000-0000-4000-8000-000000000010",'
                             '"meta":{"run_id":"00000000-0000-4000-8000-000000000010"},'
                             '"kpis":{"total":2}}')]


class ReadConn:
    def __init__(self, responses):
        self.cursor_value = ReadCursor([(*row, None) if row else row for row in responses])
        self.closed = False
    def cursor(self): return self.cursor_value
    def close(self): self.closed = True


def test_read_queries_owner_but_returns_requested_run_and_metadata(monkeypatch):
    requested = "00000000-0000-4000-8000-000000000011"
    owner = "00000000-0000-4000-8000-000000000010"
    conn = ReadConn([
        (requested, date(2026, 8, 1), datetime(2026, 10, 2), "stamp-child", "published", 5, owner),
        (owner, date(2026, 8, 1), "superseded", 5, None),
    ])
    monkeypatch.setattr(read, "_connect", lambda: conn)

    report = read.summary_report(("global",), month="2026-08", run_id=requested)

    assert report["run_id"] == requested
    assert report["meta"]["run_id"] == requested
    assert report["meta"]["source_stamp"] == "stamp-child"
    assert report["run_id"] == requested
    assert "_data_run_id" not in report["meta"]
    assert conn.cursor_value.executed[-1][1][0] == owner
    assert conn.closed


@pytest.mark.parametrize("owner_row", [
    ("00000000-0000-4000-8000-000000000010", date(2026, 8, 1), "running", 5, None),
    ("00000000-0000-4000-8000-000000000010", date(2026, 9, 1), "published", 5, None),
    ("00000000-0000-4000-8000-000000000010", date(2026, 8, 1), "published", 6, None),
    ("00000000-0000-4000-8000-000000000010", date(2026, 8, 1), "published", 5,
     "00000000-0000-4000-8000-000000000012"),
])
def test_read_rejects_invalid_owner_metadata(monkeypatch, owner_row):
    requested = "00000000-0000-4000-8000-000000000011"
    conn = ReadConn([
        (requested, date(2026, 8, 1), datetime(2026, 10, 2), "stamp", "published", 5,
         "00000000-0000-4000-8000-000000000010"),
        owner_row,
    ])
    monkeypatch.setattr(read, "_connect", lambda: conn)

    with pytest.raises(read.MissingReport, match="Rujukan hasil run tidak sah"):
        read._select_run(conn, "2026-08", requested)
