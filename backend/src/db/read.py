"""Read only the latest published MySQL run for the dashboard API."""

import json
from uuid import UUID

from db import connection
from etl_trace import TimedConnection, current, span


def _connect():
    with span("read.mysql.connect"):
        conn = connection.connect('read') if connection.split_enabled() else connection.connect()
        conn.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
        return TimedConnection(conn) if current() else conn


class InvalidQuery(ValueError):
    pass


class MissingReport(LookupError):
    pass


class ReplacedReport(LookupError):
    """Metadata exists, but this version's result has been replaced."""


def _json(value):
    return json.loads(value) if isinstance(value, (str, bytes)) else value


def _public_id(value):
    return str(UUID(bytes=bytes(value))) if isinstance(value, (bytes, bytearray)) else value


def _storage_id(value):
    return UUID(value).bytes if connection.split_enabled() else value


def _month(value):
    from datetime import datetime
    if value is None:
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m").date()
        if parsed.strftime("%Y-%m") != value:
            raise ValueError
        return parsed
    except (TypeError, ValueError) as exc:
        raise InvalidQuery("Bulan harus YYYY-MM.") from exc


def _select_run(conn, month=None, run_id=None):
    month = _month(month)
    clauses, params = ["status='published'"], []
    if run_id:
        try:
            run_id = str(UUID(run_id))
        except ValueError as exc:
            raise InvalidQuery("run_id harus UUID.") from exc
        if month is None:
            raise InvalidQuery("month wajib ketika run_id diisi.")
        clauses = ["status IN ('published','superseded')", "run_id=%s"]
        params.append(_storage_id(run_id))
    if month:
        clauses.append("period_month=%s")
        params.append(month)
    with conn.cursor() as cur:
        cur.execute("SELECT run_id,period_month,published_at,source_stamp,status,schema_version,result_run_id,payload_deleted_at "
                    "FROM runs WHERE " +
                    " AND ".join(clauses) + " ORDER BY period_month DESC LIMIT 1", tuple(params))
        row = cur.fetchone()
    if not row:
        raise MissingReport("Belum ada hasil terbit untuk bulan/versi ini.")
    requested_id, period_month, published_at, source_stamp, status, schema_version, result_run_id, deleted_at = row
    if deleted_at is not None:
        raise ReplacedReport("Hasil pemeriksaan sudah diganti. Muat hasil terbaru untuk bulan ini.")
    requested_month = period_month.strftime("%Y-%m")
    if status not in ("published", "superseded"):
        raise MissingReport("Run belum memiliki hasil terbit.")
    owner_id = requested_id if result_run_id is None else result_run_id
    if result_run_id is not None:
        with conn.cursor() as cur:
            cur.execute("""SELECT run_id,period_month,status,schema_version,result_run_id,payload_deleted_at
                FROM runs WHERE run_id=%s""", (result_run_id,))
            owner = cur.fetchone()
        if not owner:
            raise MissingReport("Run hasil yang dirujuk tidak ditemukan.")
        owner_id, owner_month, owner_status, owner_schema, owner_parent, owner_deleted = owner
        if (owner_id == requested_id or owner_parent is not None
                or owner_month != period_month or owner_schema != schema_version
                or owner_status not in ("published", "superseded")):
            raise MissingReport("Rujukan hasil run tidak sah.")
        if owner_deleted is not None:
            raise ReplacedReport("Hasil pemilik versi ini sudah diganti.")
    return {"run_id": _public_id(requested_id), "month": requested_month,
            "published_at": published_at.isoformat() if published_at else None,
            "source_stamp": source_stamp, "_data_run_id": owner_id}


def _public_meta(meta):
    """Hide internal payload ownership while retaining requested-run metadata."""
    return {key: value for key, value in meta.items() if not key.startswith("_")}


def months():
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT period_month,run_id,published_at FROM runs WHERE status='published' ORDER BY period_month DESC")
            result = [{"month": r[0].strftime("%Y-%m"), "run_id": _public_id(r[1]),
                       "published_at": r[2].isoformat()} for r in cur.fetchall()]
        return {"months": result, "default_month": result[0]["month"] if result else None}
    finally:
        conn.close()


def public_run_id():
    conn = _connect()
    try:
        return _select_run(conn)["run_id"]
    except LookupError:
        return None
    finally:
        conn.close()


def summary_report(scopes=("global", "day", "airline"), month=None, run_id=None, airline=None):
    """One connection and bounded scope query, pinned to one immutable version."""
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        where = "run_id=%s AND scope IN (" + ",".join(["%s"]*len(scopes)) + ")"
        params = (meta["_data_run_id"], *scopes)
        if airline:
            where += " AND airline_code=%s"
            params += (airline,)
        with conn.cursor() as cur:
            cur.execute("SELECT scope,payload FROM summaries WHERE " + where +
                        " ORDER BY summary_date,airline_code", params)
            rows = cur.fetchall()
    finally:
        conn.close()
    report = {"run_id": meta["run_id"], "meta": _public_meta(meta), "daily": [], "daily_by_airline": [], "scorecard": []}
    for scope, raw in rows:
        payload = _json(raw)
        if scope == "global":
            report.update(payload)
        else:
            report[{"day": "daily", "day_airline": "daily_by_airline", "airline": "scorecard"}[scope]].append(payload)
    # Keep caller identity and metadata bound to the requested run, even if a
    # legacy summary JSON happens to contain reserved identity keys.
    report["run_id"] = meta["run_id"]
    report["meta"] = _public_meta(meta)
    report["daily_by_airline"].sort(key=lambda r: (r["airline"], r["tanggal"]))
    report["scorecard"].sort(key=lambda r: (-r.get("pax", 0), r["airline"]))
    return report


def latest_report():
    # Explicit compatibility reader for tools/tests; dashboard endpoints use scopes.
    try:
        return summary_report(("global", "day", "airline", "day_airline"))
    except LookupError:
        return None


def overview(month, run_id=None):
    report = summary_report(month=month, run_id=run_id)
    return {key: report.get(key) for key in ("meta", "kpis", "metrics", "daily", "scorecard", "insights")}


def _details(cur, run_id, rows):
    if not rows:
        return
    placeholders = ",".join(["%s"] * len(rows))
    cur.execute(f"""SELECT f.row_no,d.technical,g.members FROM flight_list f
        LEFT JOIN flight_details d ON d.run_id=f.run_id AND d.row_no=f.row_no
        LEFT JOIN duplicate_groups g ON g.run_id=f.run_id AND g.group_id=f.group_id
        WHERE f.run_id=%s AND f.row_no IN ({placeholders})""", (run_id, *rows))
    for number, technical, members in cur.fetchall():
        if technical is not None:
            rows[number]["teknis"] = _json(technical)
        if members is not None:
            rows[number]["dup"]["anggota"] = _json(members)


def flight(row_no, month, run_id):
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        storage_id = meta["_data_run_id"]
        split_mode = connection.split_enabled()
        projection = "list_payload FROM flight_list" if split_mode else "row_result FROM flights"
        with conn.cursor() as cur:
            cur.execute(f"SELECT {projection} WHERE run_id=%s AND row_no=%s", (storage_id, row_no))
            row = cur.fetchone()
            if not row:
                raise MissingReport("Rekaman tidak ditemukan pada versi ini.")
            payload = _json(row[0])
            if split_mode:
                _details(cur, storage_id, {row_no: payload})
        return {**payload, "row_no": row_no, "meta": _public_meta(meta)}
    finally:
        conn.close()


def findings(mark=None, airline=None, q=None, from_date=None, to_date=None, offset=0, limit=25, month=None, run_id=None, view="summary"):
    """Filter in MySQL before pagination; return the true matching total."""
    limit = max(1, min(int(limit or 25), 200))
    offset = max(0, int(offset or 0))
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        run_id = meta["_data_run_id"]
        if view not in ("summary", "technical"):
            raise InvalidQuery("view harus summary atau technical.")
        clauses = ["run_id=%s"]
        params = [run_id]
        if mark == "valid":
            clauses.append("is_finding=0")
        else:
            clauses.append("is_finding=1")
            if mark == "lengkap":
                clauses.append("is_complete=1")
            elif mark == "tidak-lengkap":
                clauses.append("is_complete=0")
            elif mark == "tidak-sesuai":
                clauses.append("content_label='Tidak Sesuai'")
            elif mark == "warning":
                clauses.append("content_label='Warning'")
        if airline and airline != "Semua Maskapai":
            clauses.append("airline_code=%s")
            params.append(airline)
        split_mode = connection.split_enabled()
        table = 'flight_list' if split_mode else 'flights'
        if q and q.strip():
            fields = ("title", "route", "airline")
            expressions = [f"search_{field} COLLATE utf8mb4_bin" if split_mode else
                           f"LOWER(JSON_UNQUOTE(JSON_EXTRACT(row_result,'$.{field}')))"
                           for field in fields]
            clauses.append("(" + " OR ".join(f"{expr} LIKE %s ESCAPE '!'" for expr in expressions) + ")")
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
            cur.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", tuple(params))
            total = cur.fetchone()[0]
            if total and offset >= total:
                offset = max(0, total - limit)
            projection = "row_result" if view == "technical" else "JSON_REMOVE(row_result,'$.teknis','$.dup.anggota')"
            order = "flight_date IS NULL, flight_date, source_id IS NULL, source_id, row_no"
            if split_mode:
                projection, order = "list_payload", "sort_order"
            cur.execute(f"""SELECT row_no, {projection} FROM {table} WHERE {where}
                ORDER BY {order} LIMIT %s OFFSET %s""", tuple(params) + (limit, offset))
            page = {number: _json(payload) for number, payload in cur.fetchall()}
            if split_mode and view == "technical":
                _details(cur, run_id, page)
            result = [{**payload, "row_no": number} for number, payload in page.items()]
        return {"meta": _public_meta(meta), "rows": result, "total": total, "offset": min(offset, total),
                "limit": limit, "pages": (total + limit - 1) // limit if total else 0}
    finally:
        conn.close()


def run_status(month=None, run_id=None):
    requested = _month(month)
    canonical_id = None
    if run_id is not None:
        try:
            canonical_id = str(UUID(str(run_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise InvalidQuery("run_id harus UUID.") from exc
    conn = _connect()
    try:
        updated = ",status_updated_at" if connection.split_enabled() else ""
        with conn.cursor() as cur:
            if canonical_id is not None:
                cur.execute(f"""SELECT run_id,period_month,status,phase,progress_pct,error_message,payload_deleted_at{updated}
                    FROM runs WHERE run_id=%s""", (_storage_id(canonical_id),))
            else:
                cur.execute(f"""SELECT run_id,period_month,status,phase,progress_pct,error_message,payload_deleted_at{updated} FROM runs
                    WHERE (%s IS NULL OR period_month=%s) ORDER BY started_at DESC,run_id DESC LIMIT 1""",
                    (requested, requested))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        if canonical_id is not None:
            raise MissingReport("Run tidak ditemukan.")
        return {"running": False, "pct": 0, "fase": "", "run_id": None,
                "error": None, "status": None, "result_available": False,
                "month": requested.strftime("%Y-%m") if requested else None}
    result_id, period_month, status, phase, pct, error, deleted_at, *timestamps = row
    result_month = period_month.strftime("%Y-%m")
    if requested is not None and result_month != requested.strftime("%Y-%m"):
        raise InvalidQuery("run_id tidak cocok dengan bulan.")
    result = {"running": status == "running", "pct": int(pct), "fase": phase,
            "run_id": _public_id(result_id), "error": error, "status": status,
            "month": result_month,
            "result_available": status in ("published", "superseded") and deleted_at is None}
    if timestamps and timestamps[0] is not None:
        result["status_updated_at"] = timestamps[0].isoformat() + "Z"
    return result
