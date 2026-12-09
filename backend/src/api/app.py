from collections.abc import Awaitable, Callable
import re
import secrets
import time
from typing import Any, cast

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
import httpx
import mysql.connector
from starlette.background import BackgroundTask

import config
from store import db, read

# --- APP SETUP ---

config.load_env(refresh=True)
app = FastAPI(title="Data Checker Airline API", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.FRONTEND_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=500)


# Function to set no-store headers and log API activity, because polling needs fresh data without added latency
@app.middleware("http")
async def api_middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)

    # This part loads or creates the anonymous session cookie, because staff behind office NAT share one IP
    raw_vid = request.cookies.get("dca_vid", "")
    has_valid_vid = bool(re.fullmatch(r"[0-9a-f]{16}", raw_vid))  # 8 bytes as 16 lowercase hex chars
    visitor = raw_vid if has_valid_vid else secrets.token_hex(8)

    started = time.perf_counter()
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    if not has_valid_vid:
        response.set_cookie("dca_vid", visitor, httponly=True, samesite="lax", path="/")

    # This part logs real user API traffic after the response finishes, skipping status polling and healthchecks
    if request.method not in ("GET", "POST") or path == "/api/runs/status":
        return response

    ip = request.client.host if request.client else None
    elapsed_ms = int((time.perf_counter() - started) * 1000)  # seconds to milliseconds
    route = str(getattr(request.scope.get("route"), "path", path))
    args = (ip, visitor, request.method, route, response.status_code, elapsed_ms, request.url.query or None)
    response.background = BackgroundTask(db.log_user, *args)
    return response


# --- ERROR HANDLERS ---

_READ_ERRORS: tuple[tuple[type[Exception], int, str | None, str | None], ...] = (
    (db.ReplacedReport, 410, "RESULT_REPLACED", None),
    (db.MissingReport, 404, None, None),
    (db.InvalidQuery, 422, None, "Parameter tidak sah; periksa bulan dan versi."),
    (mysql.connector.Error, 503, None, "Layanan data sedang tidak tersedia. Silakan coba beberapa saat lagi."),
    (db.DatabaseConfigurationError, 503, None, "Layanan data belum siap digunakan. Silakan hubungi administrator."),
)
_ETL_ERROR_MAP = {
    401: (503, "Autentikasi layanan ETL tidak tersedia."),
    403: (503, "Autentikasi layanan ETL tidak tersedia."),
    409: (409, "Run sedang berlangsung atau run_id tidak cocok."),
    422: (422, "Parameter bulan atau run_id tidak sah."),
}
_VALID_RUN_STATES = {"queued", "running", "published", "superseded", "failed"}

for _exc_type, _status, _code, _fixed in _READ_ERRORS:
    async def _read_error_handler(
        _request: Request, exc: Exception,
        _s: int = _status, _c: str | None = _code, _f: str | None = _fixed,
    ) -> JSONResponse:
        content: dict[str, Any] = {"detail": _f if _f is not None else str(exc)}
        if _c is not None:
            content["code"] = _c
        return JSONResponse(status_code=_s, content=content)

    app.add_exception_handler(_exc_type, _read_error_handler)


# --- ETL PROXY HELPER ---

# Function to forward a simulation run request to internal etl-api, because read-api holds no DB write credentials
def _post_etl_run(month: str, run_id: str) -> httpx.Response:
    return httpx.post(
        f"{config.ETL_BASE_URL}/runs",
        params={"month": month, "run_id": run_id},
        headers={"Authorization": f"Bearer {config.ETL_CONTROL_TOKEN}"},
        timeout=20.0,
    )


# --- READ & SIMULATION ROUTES ---

# Function to list published months and simulation flag, because UI initializes filters from this payload
@app.get("/api/months")
def months() -> dict[str, Any]:
    return {**read.months(), "simulation_mode": config.SIMULATION_MODE}


# Function to return overview metrics and metadata for one month/version
@app.get("/api/overview")
def overview(month: str, run_id: str | None = None, airline: str | None = None) -> dict[str, Any]:
    return read.overview(month, run_id, airline=airline)


# Function to fetch one flight detail row, because finding rows drill down on click
@app.get("/api/flights/{row_no}")
def flight(row_no: int, month: str, run_id: str, airline: str | None = None) -> dict[str, Any]:
    return read.flight(row_no, month, run_id, airline=airline)


# Function to fetch daily series optionally filtered to one airline
@app.get("/api/daily")
def daily(airline: str | None = None, month: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
    single = bool(airline and airline not in ("", "Semua Maskapai"))
    summary = read.summary_report(("day_airline",) if single else ("day",), month, run_id, airline if single else None)
    if not summary:
        return []
    return [row for row in summary.get("daily_by_airline", []) if row.get("airline") == airline] if single else summary.get("daily", [])


# Function to query paginated findings with search and date filters
@app.get("/api/findings")
def findings(
    mark: str | None = None, airline: str | None = None, q: str | None = None,
    from_date: str | None = None, to_date: str | None = None,
    offset: int = 0, limit: int = 25, month: str | None = None, run_id: str | None = None,
    view: str = "summary", airline_view: bool = False,
) -> dict[str, Any]:
    return read.findings(
        mark=mark, airline=airline, q=q, from_date=from_date, to_date=to_date,
        offset=offset, limit=limit, month=month, run_id=run_id, view=view, airline_view=airline_view,
    )


# Function to forward a browser ETL trigger during local simulation, because browsers never see control tokens
@app.post("/api/runs")
def create_run(month: str, run_id: str, source: str = "hubnet") -> JSONResponse:
    if source != "hubnet":
        raise HTTPException(status_code=400, detail="Sumber API ini harus 'hubnet'.")
    if not config.SIMULATION_MODE:
        raise HTTPException(status_code=403, detail="Pemicu ETL hanya tersedia pada mode simulasi.")
    try:
        month_text = config.parse_month(month).strftime("%Y-%m")
        canonical_id = config.parse_run_id(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not config.ETL_CONTROL_TOKEN:
        raise HTTPException(status_code=503, detail="Token layanan ETL belum dikonfigurasi.")

    try:
        response = _post_etl_run(month_text, canonical_id)
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail=f"Status pemicu belum diketahui; periksa run_id {canonical_id}.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="Layanan ETL tidak dapat dihubungi.") from exc

    if response.status_code in (200, 202):
        try:
            raw: Any = response.json()
        except ValueError as exc:
            raise HTTPException(status_code=502, detail="Layanan ETL mengembalikan respons yang tidak sah.") from exc
        if not isinstance(raw, dict):
            raise HTTPException(status_code=502, detail="Respons ETL tidak cocok dengan permintaan.")
        body: dict[str, Any] = {str(k): v for k, v in cast(dict[Any, Any], raw).items()}
        if (
            body.get("run_id") != canonical_id
            or body.get("month") != month_text
            or body.get("status") not in _VALID_RUN_STATES
            or not isinstance(body.get("running"), bool)
        ):
            raise HTTPException(status_code=502, detail="Respons ETL tidak cocok dengan permintaan.")
        return JSONResponse(status_code=response.status_code, content=body)

    if response.status_code in _ETL_ERROR_MAP:
        status, detail = _ETL_ERROR_MAP[response.status_code]
        raise HTTPException(status_code=status, detail=detail)
    if response.status_code in (400, 503, 504):
        raise HTTPException(status_code=response.status_code, detail="Layanan ETL menolak permintaan.")
    raise HTTPException(status_code=503, detail="Layanan ETL tidak tersedia.")


# Function to check latest run/publication status for a month or run_id
@app.get("/api/runs/status")
def run_status(month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    return read.run_status(month, run_id)


# Function to record browser-side export beacons, because CSV and XLSX files are generated locally in JS
@app.post("/api/export/csv", status_code=204)
@app.post("/api/export/xlsx", status_code=204)
def log_export() -> None:
    pass
