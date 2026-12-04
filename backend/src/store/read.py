from collections.abc import Sequence
from datetime import date
import json
from operator import itemgetter
from typing import Any, cast

import config
from store import db

# --- CONSTANTS & HELPERS ---

# Exact binary match keeps whitespace/case distinctions intact for airline scoping.
_AIRLINE_MATCH = "airline_code=%s AND CAST(airline_code AS BINARY)=CAST(%s AS BINARY)"


# Function to open a read-only snapshot connection, because reports must stay consistent mid-publish
def _connect() -> Any:
    conn: Any = db.connect("read")
    conn.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
    return conn


# Function to close a read-only snapshot connection safely after rolling back its read transaction
def _close(conn: Any) -> None:
    try:
        if getattr(conn, "in_transaction", False):
            conn.rollback()
    finally:
        conn.close()


# Function to require one concrete airline code, because airline views reject blank or "Semua Maskapai"
def _required_airline(airline: str | None) -> str:
    if airline is None or not airline.strip() or airline.strip().casefold() == "semua maskapai":
        raise db.InvalidQuery("Kode satu maskapai wajib diisi.")
    return airline


# Function to resolve the target published or superseded run metadata for read queries
def _select_run(conn: Any, month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    parsed_month: date | None = None
    if month is not None:
        try:
            parsed_month = config.parse_month(month)
        except ValueError as exc:
            raise db.InvalidQuery("Bulan harus YYYY-MM.") from exc

    clauses: list[str] = ["status='published'"]
    params: list[Any] = []
    if run_id:
        try:
            run_id = config.parse_run_id(run_id)
        except ValueError as exc:
            raise db.InvalidQuery("run_id harus UUID.") from exc
        if parsed_month is None:
            raise db.InvalidQuery("month wajib ketika run_id diisi.")
        clauses = ["status IN ('published','superseded')", "run_id=%s"]
        params.append(run_id)
    if parsed_month:
        clauses.append("period_month=%s")
        params.append(parsed_month)

    with conn.cursor() as cur:
        cur.execute(
            "SELECT run_id,period_month,published_at,source_stamp,payload_deleted_at "
            "FROM runs WHERE " + " AND ".join(clauses) + " ORDER BY period_month DESC LIMIT 1",
            tuple(params),
        )
        row = cur.fetchone()
    if not row:
        raise db.MissingReport("Belum ada hasil terbit untuk bulan/versi ini.")
    req_id, period_month, published_at, source_stamp, deleted_at = row
    if deleted_at is not None:
        raise db.ReplacedReport("Hasil pemeriksaan sudah diganti. Muat hasil terbaru untuk bulan ini.")
    return {
        "run_id": req_id, "month": period_month.strftime("%Y-%m"),
        "published_at": published_at.isoformat() if published_at else None, "source_stamp": source_stamp,
    }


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
        _close(conn)


# Function to assemble precomputed summary scopes for a run, because overview and reports share them
def summary_report(
    scopes: Sequence[str] = ("global", "day", "airline"),
    month: str | None = None, run_id: str | None = None, airline: str | None = None,
) -> dict[str, Any]:
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        where = "run_id=%s AND scope IN (" + ",".join(["%s"] * len(scopes)) + ")"
        params: tuple[Any, ...] = (meta["run_id"], *scopes)
        if airline:
            where += " AND " + (f"(scope='global' OR ({_AIRLINE_MATCH}))" if "global" in scopes else _AIRLINE_MATCH)
            params += (airline, airline)
        with conn.cursor() as cur:
            cur.execute("SELECT scope,payload FROM summaries WHERE " + where + " ORDER BY summary_date,airline_code", params)
            rows = cur.fetchall()
    finally:
        _close(conn)

    daily_airline_rows: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []
    scorecard_rows: list[dict[str, Any]] = []
    report: dict[str, Any] = {"run_id": meta["run_id"], "meta": meta, "daily": daily_rows, "daily_by_airline": daily_airline_rows, "scorecard": scorecard_rows}
    scope_lists = {"day": daily_rows, "day_airline": daily_airline_rows, "airline": scorecard_rows}
    for scope, raw in rows:
        payload = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        if scope == "global":
            if airline:
                report["metrics"] = payload.get("metrics")
            else:
                report.update(payload)
        else:
            scope_lists[scope].append(payload)

    report["run_id"] = meta["run_id"]
    report["meta"] = meta
    daily_airline_rows.sort(key=itemgetter("airline", "tanggal"))
    scorecard_rows[:] = [
        r for _, _, r in sorted(
            ((-r.get("pax", 0), r["airline"], i), i, r) for i, r in enumerate(scorecard_rows)
        )
    ]
    return report


# Function to return overview KPIs for either global or single-airline scope, because payloads differ
def overview(month: str, run_id: str | None = None, airline: str | None = None) -> dict[str, Any]:
    if airline is None:
        report = summary_report(month=month, run_id=run_id)
        return {k: report.get(k) for k in ("meta", "kpis", "metrics", "daily", "scorecard")}
    airline = _required_airline(airline)
    report = summary_report(("global", "airline"), month, run_id, airline)
    fleet_raw = report.get("metrics")
    fleet: dict[str, Any] = cast(dict[str, Any], fleet_raw) if isinstance(fleet_raw, dict) else {}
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
        target_run_id = meta["run_id"]
        columns = "row_result" if airline is None else "row_result,duplicate_group"
        where = "run_id=%s AND row_no=%s"
        params: tuple[Any, ...] = (target_run_id, row_no)
        if airline is not None:
            where += " AND " + _AIRLINE_MATCH
            params += (airline, airline)
        with conn.cursor() as cur:
            cur.execute(f"SELECT {columns} FROM flights WHERE {where}", params)
            row = cur.fetchone()
            if not row:
                raise db.MissingReport("Rekaman tidak ditemukan pada versi ini.")
            result: dict[str, Any] = json.loads(row[0]) if isinstance(row[0], (str, bytes)) else row[0]

            dup_raw = result.get("dup")
            duplicate: dict[str, Any] = cast(dict[str, Any], dup_raw) if isinstance(dup_raw, dict) else {}
            if airline is not None and "anggota" in duplicate:
                members = duplicate.get("anggota")
                verified = False
                if row[1] and isinstance(members, list) and members:
                    member_list = cast(list[Any], members)
                    cur.execute(
                        f"SELECT COUNT(*), COUNT(CASE WHEN {_AIRLINE_MATCH} THEN 1 END) "
                        "FROM flights WHERE run_id=%s AND duplicate_group=%s",
                        (airline, airline, target_run_id, row[1]),
                    )
                    total, same_airline = cur.fetchone()
                    verified = total == same_airline == len(member_list) == duplicate.get("jumlah")
                if not verified:
                    del duplicate["anggota"]
        return {**result, "row_no": row_no, "meta": meta}
    finally:
        _close(conn)


# Function to page filtered findings or valid flights, because tables paginate in SQL without exposing peer data
def findings(
    mark: str | None = None, airline: str | None = None, q: str | None = None,
    from_date: Any = None, to_date: Any = None,
    offset: int = 0, limit: int = 25, month: str | None = None, run_id: str | None = None,
    view: str = "summary", airline_view: bool = False,
) -> dict[str, Any]:
    if view not in ("summary", "technical"):
        raise db.InvalidQuery("view harus summary atau technical.")
    if airline_view:
        airline = _required_airline(airline)
    limit = max(1, min(int(limit or 25), 200))
    offset = max(0, int(offset or 0))
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        clauses: list[str] = ["run_id=%s"]
        params: list[Any] = [meta["run_id"]]
        if mark == "valid":
            clauses.append("is_finding=0")
        else:
            clauses.append("is_finding=1")
            mark_clauses = {
                "lengkap": "is_complete=1", "tidak-lengkap": "is_complete=0",
                "tidak-sesuai": "content_label='Tidak Sesuai'", "warning": "content_label='Warning'",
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

        where = " AND ".join(clauses)
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM flights WHERE {where}", tuple(params))
            total = int(cur.fetchone()[0])
            if total and offset >= total:
                offset = max(0, total - limit)
            projection = "JSON_REMOVE(row_result,'$.teknis','$.dup.anggota')"
            if view == "technical":
                projection = "JSON_REMOVE(row_result,'$.dup.anggota')" if airline_view else "row_result"
            cur.execute(
                f"SELECT row_no, {projection} FROM flights WHERE {where} "
                "ORDER BY flight_date IS NULL, flight_date, source_id IS NULL, source_id, row_no LIMIT %s OFFSET %s",
                tuple(params) + (limit, offset),
            )
            rows = [
                {**(json.loads(row[1]) if isinstance(row[1], (str, bytes)) else row[1]), "row_no": row[0]}
                for row in cur.fetchall()
            ]
        return {
            "meta": meta, "rows": rows, "total": total,
            "offset": min(offset, total), "limit": limit,
            "pages": (total + limit - 1) // limit if total else 0,
        }
    finally:
        _close(conn)


# --- STATUS QUERIES ---

# Function to report active or latest ETL run progress directly from DB2 runs, because status lives in one table
def run_status(month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    requested: date | None = None
    if month is not None:
        try:
            requested = config.parse_month(month)
        except ValueError as exc:
            raise db.InvalidQuery("Bulan harus YYYY-MM.") from exc

    canonical_id: str | None = None
    if run_id is not None:
        try:
            canonical_id = config.parse_run_id(run_id)
        except ValueError as exc:
            raise db.InvalidQuery("run_id harus UUID.") from exc

    conn = _connect()
    try:
        with conn.cursor() as cur:
            if canonical_id is not None:
                cur.execute(
                    "SELECT run_id,period_month,status,phase,progress_pct,error_message,payload_deleted_at "
                    "FROM runs WHERE run_id=%s", (canonical_id,),
                )
            else:
                cur.execute(
                    "SELECT run_id,period_month,status,phase,progress_pct,error_message,payload_deleted_at "
                    "FROM runs WHERE (%s IS NULL OR period_month=%s) ORDER BY started_at DESC,run_id DESC LIMIT 1",
                    (requested, requested),
                )
            row = cur.fetchone()
    finally:
        _close(conn)

    if row is None:
        if canonical_id is not None:
            raise db.MissingReport("Run tidak ditemukan.")
        return {
            "running": False, "pct": 0, "fase": "", "run_id": None, "error": None,
            "status": None, "result_available": False, "month": requested.strftime("%Y-%m") if requested else None,
        }

    result_id, period_month, status, phase, pct, error, deleted_at = row
    result_month = period_month.strftime("%Y-%m")
    if requested is not None and result_month != requested.strftime("%Y-%m"):
        raise db.InvalidQuery("run_id tidak cocok dengan bulan.")
    return {
        "running": status in ("queued", "running"), "pct": int(pct), "fase": phase,
        "run_id": result_id, "error": error, "status": status, "month": result_month,
        "result_available": status in ("published", "superseded") and deleted_at is None,
    }
