from collections.abc import Awaitable, Callable
from typing import Any, cast

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
import mysql.connector

from api import reports
import config
from store import errors, read

# --- APP SETUP ---

app = FastAPI(title="Data Checker Airline API", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.FRONTEND_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Function to disable browser caching on JSON endpoints, because UI polling reads live run status
@app.middleware("http")
async def no_store(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# --- ERROR HANDLERS ---

_READ_ERRORS: tuple[tuple[type[Exception], int, str | None, str | None], ...] = (
    (read.ReplacedReport, 410, "RESULT_REPLACED", None),
    (read.MissingReport, 404, None, None),
    (read.InvalidQuery, 422, None, "Parameter tidak sah; periksa bulan dan versi."),
    (mysql.connector.Error, 503, None, "Layanan data sedang tidak tersedia. Silakan coba beberapa saat lagi."),
    (errors.DatabaseConfigurationError, 503, None, "Layanan data belum siap digunakan. Silakan hubungi administrator."),
)

_ETL_ERROR_MAP = {
    401: (503, "Autentikasi layanan ETL tidak tersedia."),
    403: (503, "Autentikasi layanan ETL tidak tersedia."),
    409: (409, "Run sedang berlangsung atau run_id tidak cocok."),
    422: (422, "Parameter bulan atau run_id tidak sah."),
}
_VALID_RUN_STATES = {"running", "ingested", "published", "superseded", "failed"}


# Function to bind typed read/DB exceptions to HTTP JSON responses, because API errors never leak internals
def _register_error_handlers() -> None:
    for exc_type, status, code, fixed_detail in _READ_ERRORS:
        async def handler(
            _request: Request,
            exc: Exception,
            _status: int = status,
            _code: str | None = code,
            _fixed: str | None = fixed_detail,
        ) -> JSONResponse:
            content: dict[str, Any] = {"detail": _fixed if _fixed is not None else str(exc)}
            if _code is not None:
                content["code"] = _code
            return JSONResponse(status_code=_status, content=content)

        app.add_exception_handler(exc_type, handler)


_register_error_handlers()


# --- ETL PROXY HELPERS ---

# Function to forward a run request to etl-control, because read-api never spawns workers directly
def _post_etl_run(month: str, run_id: str) -> httpx.Response:
    return httpx.post(
        f"{config.ETL_BASE_URL}/runs",
        params={"month": month, "run_id": run_id},
        headers={"Authorization": f"Bearer {config.ETL_CONTROL_TOKEN}"},
        timeout=max(config.ETL_REQUEST_TIMEOUT_SECONDS, config.ETL_START_TIMEOUT_SECONDS + 5),
    )


# Function to validate etl-control's JSON receipt, because mismatched run responses must reject cleanly
def _decode_etl_receipt(response: httpx.Response, expected_month: str, canonical_id: str) -> JSONResponse:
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
            or body.get("month") != expected_month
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


# Function to fetch headline KPI totals for a version
@app.get("/api/kpis")
def kpis(month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    return reports.kpis(month, run_id)


# Function to fetch quality metric percentages for a version
@app.get("/api/metrics")
def metrics(month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    return reports.metrics(month, run_id)


# Function to fetch day/week/month aggregated trend series
@app.get("/api/trends")
def trends(period: str = "day", month: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
    return reports.trends(period, month, run_id)


# Function to fetch daily series optionally filtered to one airline
@app.get("/api/daily")
def daily(airline: str | None = None, month: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
    return reports.daily_by_airline(airline, month, run_id)


# Function to query paginated findings with search and date filters
@app.get("/api/findings")
def findings(
    mark: str | None = None, airline: str | None = None, q: str | None = None,
    from_date: str | None = None, to_date: str | None = None,
    offset: int = 0, limit: int = 25, month: str | None = None, run_id: str | None = None,
    view: str = "summary", airline_view: bool = False,
) -> dict[str, Any]:
    return reports.findings(
        mark=mark, airline=airline, q=q, from_date=from_date, to_date=to_date,
        offset=offset, limit=limit, month=month, run_id=run_id, view=view, airline_view=airline_view,
    )


# Function to fetch airline scorecard rankings for a version
@app.get("/api/scorecard")
def scorecard(month: str | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
    return reports.scorecard(month, run_id)


# Function to fetch narrative quality insights for a version
@app.get("/api/insights")
def insights(month: str | None = None, run_id: str | None = None) -> list[Any]:
    return reports.insights(month, run_id)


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
    return _decode_etl_receipt(response, month_text, canonical_id)


# Function to check latest run/publication status for a month or run_id
@app.get("/api/runs/status")
def run_status(month: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    return read.run_status(month, run_id)
