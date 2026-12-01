from collections.abc import Sequence
from datetime import date
import json
from typing import Any, cast

import config
from etl_trace import TimedConnection, current, span
from store import connection

# --- ERRORS & CONSTANTS ---

# Exact binary match keeps whitespace/case distinctions intact for airline scoping.
_AIRLINE_MATCH = "airline_code=%s AND CAST(airline_code AS BINARY)=CAST(%s AS BINARY)"


class InvalidQuery(ValueError):
    pass


class MissingReport(LookupError):
    pass


class ReplacedReport(LookupError):
    pass


# --- SNAPSHOT & RUN HELPERS ---

# Function to open a read-only snapshot connection, because reports must stay consistent mid-publish
def _connect() -> Any:
    with span("read.mysql.connect"):
        conn: Any = connection.connect("read") if connection.split_enabled() else connection.connect()
        # Pin the whole request to one snapshot, otherwise a publish mid-request gives half old, half new data.
        conn.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        return TimedConnection(conn) if current() else conn


# Function to decode JSON columns when returned as raw strings or bytes, because drivers vary
def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, (str, bytes)) else value


# Function to require one concrete airline code, because airline views reject blank or "Semua Maskapai"
def _required_airline(airline: str | None) -> str:
    if airline is None:
        raise InvalidQuery("Kode satu maskapai wajib diisi.")
    code = airline.strip()
    if not code or code.casefold() == "semua maskapai":
        raise InvalidQuery("Kode satu maskapai wajib diisi.")
    return airline


# Function to parse an optional month filter, because bad query strings must fail as InvalidQuery
def _parse_month(value: object) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidQuery("Bulan harus YYYY-MM.")
    try:
        return config.parse_month(value)
    except ValueError as exc:
        raise InvalidQuery("Bulan harus YYYY-MM.") from exc


# Function to validate a requested run UUID, because invalid IDs must return 400-level query errors
def _parse_run_id(value: str) -> str:
    try:
        return config.parse_run_id(value)
    except ValueError as exc:
        raise InvalidQuery("run_id harus UUID.") from exc


# Function to resolve the target run and underlying data owner, because alias runs reuse a root run_id
def _select_run(conn: Any, month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    # Build query filters for either the latest published month or a specific requested run_id.
    parsed_month = _parse_month(month)
    clauses: list[str] = ["status='published'"]
    params: list[Any] = []
    if run_id:
        run_id = _parse_run_id(run_id)
        if parsed_month is None:
            raise InvalidQuery("month wajib ketika run_id diisi.")
        clauses = ["status IN ('published','superseded')", "run_id=%s"]
        params.append(run_id)
    if parsed_month:
        clauses.append("period_month=%s")
        params.append(parsed_month)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT run_id,period_month,published_at,source_stamp,status,schema_version,result_run_id,payload_deleted_at "
            "FROM runs WHERE " + " AND ".join(clauses) + " ORDER BY period_month DESC LIMIT 1",
            tuple(params),
        )
        row = cur.fetchone()
    if not row:
        if run_id and connection.split_enabled():
            pending = _checkpoint_status(conn, parsed_month, run_id)
            if pending and pending["status"] == "superseded":
                raise ReplacedReport("Versi sumber sudah digantikan sebelum publikasi.")
        raise MissingReport("Belum ada hasil terbit untuk bulan/versi ini.")

    req_id, period_month, published_at, source_stamp, status, schema_ver, result_run_id, deleted_at = row
    if deleted_at is not None:
        raise ReplacedReport("Hasil pemeriksaan sudah diganti. Muat hasil terbaru untuk bulan ini.")
    if status not in ("published", "superseded"):
        raise MissingReport("Run belum memiliki hasil terbit.")

    # Resolve root owner row when result_run_id aliases an earlier reusable computation.
    owner_id = req_id if result_run_id is None else result_run_id
    if result_run_id is not None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT run_id,period_month,status,schema_version,result_run_id,payload_deleted_at "
                "FROM runs WHERE run_id=%s",
                (result_run_id,),
            )
            owner = cur.fetchone()
        if not owner:
            raise MissingReport("Run hasil yang dirujuk tidak ditemukan.")
        owner_id, owner_month, owner_status, owner_schema, owner_parent, owner_deleted = owner
        if (
            owner_id == req_id or owner_parent is not None
            or owner_month != period_month or owner_schema != schema_ver
            or owner_status not in ("published", "superseded")
        ):
            raise MissingReport("Rujukan hasil run tidak sah.")
        if owner_deleted is not None:
            raise ReplacedReport("Hasil pemilik versi ini sudah diganti.")

    return {
        "run_id": req_id,
        "month": period_month.strftime("%Y-%m"),
        "published_at": published_at.isoformat() if published_at else None,
        "source_stamp": source_stamp,
        "_data_run_id": owner_id,              # stripped before returning metadata to callers
    }


# Function to strip internal underscore keys from run metadata, because _data_run_id is DB-only
def _public_meta(meta: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in meta.items() if not k.startswith("_")}


# --- REPORT QUERIES ---

# Function to list published report months, because the UI selector defaults to the newest month
def months() -> dict[str, Any]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT period_month,run_id,published_at FROM runs WHERE status='published' ORDER BY period_month DESC")
            items = [{"month": r[0].strftime("%Y-%m"), "run_id": r[1], "published_at": r[2].isoformat()} for r in cur.fetchall()]
        return {"months": items, "default_month": items[0]["month"] if items else None}
    finally:
        conn.close()


# Function to fetch the latest published run_id, because callers need a quick availability check
def public_run_id() -> str | None:
    conn = _connect()
    try:
        return str(_select_run(conn)["run_id"])
    except LookupError:
        return None
    finally:
        conn.close()


# Function to sort daily-by-airline rows deterministically, because JSON order is not guaranteed
def _airline_day_key(row: dict[str, Any]) -> tuple[Any, Any]:
    return (row["airline"], row["tanggal"])


# Function to rank airline scorecards by passenger volume descending, because top carriers lead the table
def _scorecard_key(row: dict[str, Any]) -> tuple[Any, Any]:
    return (-row.get("pax", 0), row["airline"])


# Function to assemble precomputed summary scopes for a run, because overview and reports share them
def summary_report(
    scopes: Sequence[str] = ("global", "day", "airline"),
    month: str | None = None,
    run_id: str | None = None,
    airline: str | None = None,
) -> dict[str, Any]:
    # Query only the requested scopes, optionally narrowed to a single airline.
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        where = "run_id=%s AND scope IN (" + ",".join(["%s"] * len(scopes)) + ")"
        params: tuple[Any, ...] = (meta["_data_run_id"], *scopes)
        if airline:
            match = f"(scope='global' OR ({_AIRLINE_MATCH}))" if "global" in scopes else _AIRLINE_MATCH
            where += " AND " + match
            params += (airline, airline)
        with conn.cursor() as cur:
            cur.execute("SELECT scope,payload FROM summaries WHERE " + where + " ORDER BY summary_date,airline_code", params)
            rows = cur.fetchall()
    finally:
        conn.close()

    # Reconstruct typed summary buckets from stored scope rows.
    daily_airline_rows: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []
    scorecard_rows: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "run_id": meta["run_id"], "meta": _public_meta(meta),
        "daily": daily_rows, "daily_by_airline": daily_airline_rows, "scorecard": scorecard_rows,
    }
    scope_lists = {"day": daily_rows, "day_airline": daily_airline_rows, "airline": scorecard_rows}
    for scope, raw in rows:
        payload = _json(raw)
        if scope == "global":
            if airline:
                report["metrics"] = payload.get("metrics")  # airline view only reads fleet baseline metrics
            else:
                report.update(payload)
        else:
            scope_lists[scope].append(payload)
    # Keep identity bound to the requested run even if stored JSON holds legacy keys.
    report["run_id"] = meta["run_id"]
    report["meta"] = _public_meta(meta)
    daily_airline_rows.sort(key=_airline_day_key)
    scorecard_rows.sort(key=_scorecard_key)
    return report


# Function to fetch all summary scopes for the latest published run, because /report/latest serves full exports
def latest_report() -> dict[str, Any] | None:
    try:
        return summary_report(("global", "day", "airline", "day_airline"))
    except LookupError:
        return None


# Function to return overview KPIs for either global or single-airline scope, because payloads differ
def overview(month: str, run_id: str | None = None, airline: str | None = None) -> dict[str, Any]:
    if airline is None:
        report = summary_report(month=month, run_id=run_id)
        return {k: report.get(k) for k in ("meta", "kpis", "metrics", "daily", "scorecard", "insights")}

    airline = _required_airline(airline)
    report = summary_report(("global", "airline"), month, run_id, airline)
    fleet_raw: Any = report.get("metrics")
    fleet = cast(dict[str, Any], fleet_raw) if isinstance(fleet_raw, dict) else {}
    return {
        "meta": report["meta"],
        "scorecard": [row for row in report["scorecard"] if row.get("airline") == airline],
        "metrics": {k: fleet.get(k) for k in ("kelengkapan", "kesesuaian", "kewajaran", "keunikan")},
    }


# Function to load one flight detail row with cross-airline duplicate isolation, because carriers cannot see peers
def flight(row_no: int, month: str, run_id: str, airline: str | None = None) -> dict[str, Any]:
    if airline is not None:
        airline = _required_airline(airline)
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        owner = meta["_data_run_id"]
        columns = "row_result" if airline is None else "row_result,duplicate_group"
        where = "run_id=%s AND row_no=%s"
        params: tuple[Any, ...] = (owner, row_no)
        if airline is not None:
            where += " AND " + _AIRLINE_MATCH
            params += (airline, airline)
        with conn.cursor() as cur:
            cur.execute(f"SELECT {columns} FROM flights WHERE {where}", params)
            row = cur.fetchone()
            if not row:
                raise MissingReport("Rekaman tidak ditemukan pada versi ini.")
            result: dict[str, Any] = _json(row[0])

            # If a duplicate group mixes two airlines, nuke the member list on airline-scoped views.
            dup_raw: Any = result.get("dup")
            duplicate = cast(dict[str, Any], dup_raw) if isinstance(dup_raw, dict) else {}
            if airline is not None and "anggota" in duplicate:
                members_raw: Any = duplicate.get("anggota")
                verified = False
                if row[1] and isinstance(members_raw, list) and members_raw:
                    members = cast(list[Any], members_raw)
                    cur.execute(
                        f"SELECT COUNT(*), COUNT(CASE WHEN {_AIRLINE_MATCH} THEN 1 END) "
                        "FROM flights WHERE run_id=%s AND duplicate_group=%s",
                        (airline, airline, owner, row[1]),
                    )
                    total, same_airline = cur.fetchone()
                    verified = total == same_airline == len(members) == duplicate.get("jumlah")
                if not verified:
                    del duplicate["anggota"]  # hide other airlines' rows
        return {**result, "row_no": row_no, "meta": _public_meta(meta)}
    finally:
        conn.close()


# Function to build parameterized SQL filters for findings queries, because count and page selects share them
def _finding_filters(
    run_id: str,
    mark: str | None,
    airline: str | None,
    q: str | None,
    from_date: Any,
    to_date: Any,
    airline_view: bool,
) -> tuple[str, list[Any]]:
    clauses: list[str] = ["run_id=%s"]
    params: list[Any] = [run_id]
    if mark == "valid":
        clauses.append("is_finding=0")
    else:
        clauses.append("is_finding=1")
        mark_clauses = {
            "lengkap": "is_complete=1",
            "tidak-lengkap": "is_complete=0",
            "tidak-sesuai": "content_label='Tidak Sesuai'",
            "warning": "content_label='Warning'",
            "duplikat": "is_duplicate=1",
        }
        if mark in mark_clauses:
            clauses.append(mark_clauses[mark])
    if airline_view:
        clauses.append(_AIRLINE_MATCH)
        params.extend((airline, airline))
    elif airline and airline != "Semua Maskapai":
        clauses.append("airline_code=%s")
        params.append(airline)
    if q and q.strip():
        fields = ("title", "route", "airline")
        clauses.append("(" + " OR ".join(
            f"LOWER(JSON_UNQUOTE(JSON_EXTRACT(row_result,'$.{f}'))) LIKE %s ESCAPE '!'" for f in fields
        ) + ")")
        pattern = "%" + q.strip().lower().replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        params.extend([pattern] * len(fields))
    if from_date:
        clauses.append("flight_date >= %s")
        params.append(from_date)
    if to_date:
        clauses.append("flight_date <= %s")
        params.append(to_date)
    return " AND ".join(clauses), params


# Function to page filtered findings or valid flights, because tables paginate in SQL without exposing peer data
def findings(
    mark: str | None = None, airline: str | None = None, q: str | None = None,
    from_date: Any = None, to_date: Any = None,
    offset: int = 0, limit: int = 25, month: str | None = None, run_id: str | None = None,
    view: str = "summary", airline_view: bool = False,
) -> dict[str, Any]:
    if airline_view:
        airline = _required_airline(airline)
    limit = max(1, min(int(limit or 25), 200))
    offset = max(0, int(offset or 0))
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        if view not in ("summary", "technical"):
            raise InvalidQuery("view harus summary atau technical.")
        where, params = _finding_filters(meta["_data_run_id"], mark, airline, q, from_date, to_date, airline_view)
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM flights WHERE {where}", tuple(params))
            total = int(cur.fetchone()[0])
            if total and offset >= total:
                offset = max(0, total - limit)
            # Strip technical details in summary view and duplicate members in airline views.
            projection = "JSON_REMOVE(row_result,'$.teknis','$.dup.anggota')"
            if view == "technical":
                projection = "JSON_REMOVE(row_result,'$.dup.anggota')" if airline_view else "row_result"
            cur.execute(
                f"SELECT row_no, {projection} FROM flights WHERE {where} "
                "ORDER BY flight_date IS NULL, flight_date, source_id IS NULL, source_id, row_no LIMIT %s OFFSET %s",
                tuple(params) + (limit, offset),
            )
            rows = [{**_json(row[1]), "row_no": row[0]} for row in cur.fetchall()]
        return {
            "meta": _public_meta(meta), "rows": rows, "total": total,
            "offset": min(offset, total), "limit": limit,
            "pages": (total + limit - 1) // limit if total else 0,
        }
    finally:
        conn.close()


# --- STATUS QUERIES ---

# Function to synthesize status from builder checkpoints, because split-DB runs exist before publishing to runs
def _checkpoint_status(conn: Any, month: date | None, run_id: str | None = None) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT run_id,period_month,source_status,build_status,last_error FROM builder_checkpoints "
            "WHERE (%s IS NULL OR period_month=%s) AND (%s IS NULL OR run_id=%s) "
            "ORDER BY source_sequence DESC LIMIT 1",
            (month, month, run_id, run_id),
        )
        row = cur.fetchone()
    if not row or row[3] == "published":
        return None
    identity, period, source_state, build_state, error = row
    if source_state == "failed" or build_state == "failed":
        state = "failed"
    elif build_state == "superseded":
        state = "superseded"
    else:
        state = "running"
    phase = {"failed": "Gagal", "superseded": "Digantikan sebelum publikasi", "running": "Menunggu pemeriksaan dan publikasi"}[state]
    return {
        "run_id": identity, "month": period.strftime("%Y-%m"), "status": state,
        "running": state == "running", "pct": 100 if state == "superseded" else 5,
        "fase": phase, "error": error, "result_available": False,
    }


# Function to report active or latest ETL run progress, because UI polling tracks both runs and checkpoints
def run_status(month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    requested = _parse_month(month)
    canonical_id = _parse_run_id(run_id) if run_id is not None else None
    conn = _connect()
    try:
        with conn.cursor() as cur:
            if canonical_id is not None:
                cur.execute(
                    "SELECT run_id,period_month,status,phase,progress_pct,error_message,payload_deleted_at "
                    "FROM runs WHERE run_id=%s",
                    (canonical_id,),
                )
            else:
                cur.execute(
                    "SELECT run_id,period_month,status,phase,progress_pct,error_message,payload_deleted_at "
                    "FROM runs WHERE (%s IS NULL OR period_month=%s) ORDER BY started_at DESC,run_id DESC LIMIT 1",
                    (requested, requested),
                )
            row = cur.fetchone()
        # Prefer newer or superseded split-DB checkpoints over an older or interrupted run row.
        interrupted = row is not None and row[5] == "InterruptedBuild" and row[2] == "failed"
        if connection.split_enabled():
            pending = _checkpoint_status(conn, requested, canonical_id)
            if pending and (not row or pending["run_id"] != row[0] or (interrupted and pending["status"] == "superseded")):
                return pending
    finally:
        conn.close()
    if not row:
        if canonical_id is not None:
            raise MissingReport("Run tidak ditemukan.")
        return {
            "running": False, "pct": 0, "fase": "", "run_id": None, "error": None,
            "status": None, "result_available": False, "month": requested.strftime("%Y-%m") if requested else None,
        }
    result_id, period_month, status, phase, pct, error, deleted_at = row
    result_month = period_month.strftime("%Y-%m")
    if requested is not None and result_month != requested.strftime("%Y-%m"):
        raise InvalidQuery("run_id tidak cocok dengan bulan.")
    return {
        "running": status == "running", "pct": int(pct), "fase": phase,
        "run_id": result_id, "error": error, "status": status, "month": result_month,
        "result_available": status in ("published", "superseded") and deleted_at is None,
    }
