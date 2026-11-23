"""Read only the latest published MySQL run for the dashboard API."""

import json

from db import connection
from etl_trace import TimedConnection, current, span


# Use the indexed comparison and require an exact match, including whitespace.
_AIRLINE_MATCH = "airline_code=%s AND CAST(airline_code AS BINARY)=CAST(%s AS BINARY)"


def _connect():
    with span("read.mysql.connect"):
        conn = connection.connect("read") if connection.split_enabled() else connection.connect()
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


def _required_airline(airline):
    code = (airline or "").strip()
    if not code or code.casefold() == "semua maskapai":
        raise InvalidQuery("Kode satu maskapai wajib diisi.")
    return airline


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
        from uuid import UUID
        try:
            run_id = str(UUID(run_id))
        except ValueError as exc:
            raise InvalidQuery("run_id harus UUID.") from exc
        if month is None:
            raise InvalidQuery("month wajib ketika run_id diisi.")
        clauses = ["status IN ('published','superseded')", "run_id=%s"]
        params.append(run_id)
    if month:
        clauses.append("period_month=%s")
        params.append(month)
    with conn.cursor() as cur:
        cur.execute("SELECT run_id,period_month,published_at,source_stamp,status,schema_version,result_run_id,payload_deleted_at "
                    "FROM runs WHERE " +
                    " AND ".join(clauses) + " ORDER BY period_month DESC LIMIT 1", tuple(params))
        row = cur.fetchone()
    if not row:
        if run_id and connection.split_enabled():
            pending = _checkpoint_status(conn, month, run_id)
            if pending and pending["status"] == "superseded":
                raise ReplacedReport("Versi sumber sudah digantikan sebelum publikasi.")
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
    return {"run_id": requested_id, "month": requested_month,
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
            result = [{"month": r[0].strftime("%Y-%m"), "run_id": r[1],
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
            match = f"(scope='global' OR ({_AIRLINE_MATCH}))" if "global" in scopes else _AIRLINE_MATCH
            where += " AND " + match
            params += (airline, airline)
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
            if airline:
                report["metrics"] = payload.get("metrics")
            else:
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


def overview(month, run_id=None, airline=None):
    if airline is None:
        report = summary_report(month=month, run_id=run_id)
        return {key: report.get(key) for key in ("meta", "kpis", "metrics", "daily", "scorecard", "insights")}

    airline = _required_airline(airline)
    report = summary_report(("global", "airline"), month, run_id, airline)
    fleet = report.get("metrics") or {}
    return {
        "meta": report["meta"],
        "scorecard": [row for row in report["scorecard"] if row.get("airline") == airline],
        "metrics": {key: fleet.get(key) for key in ("kelengkapan", "kesesuaian", "kewajaran", "keunikan")},
    }


def flight(row_no, month, run_id, airline=None):
    if airline is not None:
        airline = _required_airline(airline)
    conn = _connect()
    try:
        meta = _select_run(conn, month, run_id)
        owner = meta["_data_run_id"]
        columns = "row_result" if airline is None else "row_result,duplicate_group"
        where = "run_id=%s AND row_no=%s"
        params = (owner, row_no)
        if airline is not None:
            where += " AND " + _AIRLINE_MATCH
            params += (airline, airline)
        with conn.cursor() as cur:
            cur.execute(f"SELECT {columns} FROM flights WHERE {where}", params)
            row = cur.fetchone()
            if not row:
                raise MissingReport("Rekaman tidak ditemukan pada versi ini.")
            result = _json(row[0])
            duplicate = result.get("dup") or {}
            if airline is not None and "anggota" in duplicate:
                members = duplicate["anggota"]
                verified = False
                if row[1] and isinstance(members, list) and members:
                    cur.execute(
                        f"SELECT COUNT(*), COUNT(CASE WHEN {_AIRLINE_MATCH} THEN 1 END) "
                        "FROM flights WHERE run_id=%s AND duplicate_group=%s",
                        (airline, airline, owner, row[1]),
                    )
                    total, same_airline = cur.fetchone()
                    verified = total == same_airline == len(members) == duplicate.get("jumlah")
                if not verified:
                    del duplicate["anggota"]
        return {**result, "row_no": row_no, "meta": _public_meta(meta)}
    finally:
        conn.close()


def findings(mark=None, airline=None, q=None, from_date=None, to_date=None, offset=0, limit=25,
             month=None, run_id=None, view="summary", airline_view=False):
    """Filter in MySQL before pagination; return the true matching total."""
    if airline_view:
        airline = _required_airline(airline)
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
        if airline_view:
            clauses.append(_AIRLINE_MATCH)
            params.extend((airline, airline))
        elif airline and airline != "Semua Maskapai":
            clauses.append("airline_code=%s")
            params.append(airline)
        if q and q.strip():
            fields = ("title", "route", "airline")
            clauses.append("(" + " OR ".join(
                f"LOWER(JSON_UNQUOTE(JSON_EXTRACT(row_result,'$.{field}'))) LIKE %s ESCAPE '!'"
                for field in fields) + ")")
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
            total = cur.fetchone()[0]
            if total and offset >= total:
                offset = max(0, total - limit)
            projection = "JSON_REMOVE(row_result,'$.teknis','$.dup.anggota')"
            if view == "technical":
                projection = "JSON_REMOVE(row_result,'$.dup.anggota')" if airline_view else "row_result"
            cur.execute(f"""SELECT row_no, {projection} FROM flights WHERE {where}
                ORDER BY flight_date IS NULL, flight_date, source_id IS NULL, source_id, row_no LIMIT %s OFFSET %s""",
                tuple(params) + (limit, offset))
            result = [{**_json(row[1]), "row_no": row[0]} for row in cur.fetchall()]
        return {"meta": _public_meta(meta), "rows": result, "total": total, "offset": min(offset, total),
                "limit": limit, "pages": (total + limit - 1) // limit if total else 0}
    finally:
        conn.close()


def _checkpoint_status(conn, month, run_id=None):
    """Report unpublished source versions from the DB2 mirror only."""
    with conn.cursor() as cur:
        cur.execute("""SELECT run_id,period_month,source_status,build_status,last_error
            FROM builder_checkpoints WHERE (%s IS NULL OR period_month=%s)
            AND (%s IS NULL OR run_id=%s)
            ORDER BY source_sequence DESC LIMIT 1""",
            (month, month, run_id, run_id))
        row = cur.fetchone()
    if not row:
        return None
    identity, period, source_state, build_state, error = row
    if build_state == "published":
        return None
    state = "failed" if source_state == "failed" or build_state == "failed" else (
        "superseded" if build_state == "superseded" else "running")
    phase = {"failed": "Gagal", "superseded": "Digantikan sebelum publikasi",
             "running": "Menunggu pemeriksaan dan publikasi"}[state]
    return {"run_id": identity, "month": period.strftime("%Y-%m"),
            "status": state, "running": state == "running", "pct": 100 if state == "superseded" else 5,
            "fase": phase, "error": error, "result_available": False}


def run_status(month=None, run_id=None):
    requested = _month(month)
    canonical_id = None
    if run_id is not None:
        from uuid import UUID
        try:
            canonical_id = str(UUID(str(run_id)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise InvalidQuery("run_id harus UUID.") from exc
    conn = _connect()
    try:
        with conn.cursor() as cur:
            if canonical_id is not None:
                cur.execute("""SELECT run_id,period_month,status,phase,progress_pct,error_message,payload_deleted_at
                    FROM runs WHERE run_id=%s""", (canonical_id,))
            else:
                cur.execute("""SELECT run_id,period_month,status,phase,progress_pct,error_message,payload_deleted_at FROM runs
                    WHERE (%s IS NULL OR period_month=%s) ORDER BY started_at DESC,run_id DESC LIMIT 1""",
                    (requested, requested))
            row = cur.fetchone()
        interrupted = row is not None and row[5] == "InterruptedBuild" and row[2] == "failed"
        if connection.split_enabled():
            pending = _checkpoint_status(conn, requested, canonical_id)
            # Keep the original response for stored run history. An interrupted
            # build is superseded publicly only after a newer source is chosen.
            if pending and (not row or pending["run_id"] != row[0]
                            or (interrupted and pending["status"] == "superseded")):
                return pending
    finally:
        conn.close()
    if not row:
        if canonical_id is not None:
            raise MissingReport("Run tidak ditemukan.")
        return {"running": False, "pct": 0, "fase": "", "run_id": None,
                "error": None, "status": None, "result_available": False,
                "month": requested.strftime("%Y-%m") if requested else None}
    result_id, period_month, status, phase, pct, error, deleted_at = row
    result_month = period_month.strftime("%Y-%m")
    if requested is not None and result_month != requested.strftime("%Y-%m"):
        raise InvalidQuery("run_id tidak cocok dengan bulan.")
    return {"running": status == "running", "pct": int(pct), "fase": phase,
            "run_id": result_id, "error": error, "status": status,
            "month": result_month,
            "result_available": status in ("published", "superseded") and deleted_at is None}
