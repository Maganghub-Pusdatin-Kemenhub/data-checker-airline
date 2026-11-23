from argparse import ArgumentTypeError
from uuid import UUID

import config
import httpx
import mysql.connector
from db import connection, read
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from services import report_service
from worker import parse_month

app = FastAPI(title="Data Checker Airline API", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.FRONTEND_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def no_store(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(read.MissingReport)
async def missing(request, exc):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(read.ReplacedReport)
async def replaced(request, exc):
    return JSONResponse(status_code=410, content={"code": "RESULT_REPLACED", "detail": str(exc)})


@app.exception_handler(read.InvalidQuery)
async def invalid(request, exc):
    return JSONResponse(status_code=422, content={"detail": "Parameter tidak sah; periksa bulan dan versi."})


@app.exception_handler(mysql.connector.Error)
async def unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": "MySQL tidak tersedia. Tidak ada sumber pengganti."})


@app.exception_handler(connection.DatabaseConfigurationError)
async def database_configuration_unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": "Konfigurasi MySQL belum lengkap."})


@app.get("/api/months")
def months():
    return {**read.months(), "simulation_mode": config.SIMULATION_MODE}


@app.get("/api/overview")
def overview(month: str, run_id: str | None = None, airline: str | None = None):
    return read.overview(month, run_id, airline=airline)


@app.get("/api/flights/{row_no}")
def flight(row_no: int, month: str, run_id: str, airline: str | None = None):
    return read.flight(row_no, month, run_id, airline=airline)


@app.get("/api/kpis")
def kpis(month: str | None = None, run_id: str | None = None):
    return report_service.kpis(month, run_id)


@app.get("/api/metrics")
def metrics(month: str | None = None, run_id: str | None = None):
    return report_service.metrics(month, run_id)


@app.get("/api/trends")
def trends(period: str = "day", month: str | None = None, run_id: str | None = None):
    return report_service.trends(period, month, run_id)


@app.get("/api/daily")
def daily(airline: str | None = None, month: str | None = None, run_id: str | None = None):
    return report_service.daily_by_airline(airline, month, run_id)


@app.get("/api/findings")
def findings(
    mark: str | None = None,
    airline: str | None = None,
    q: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    offset: int = 0,
    limit: int = 25,
    month: str | None = None,
    run_id: str | None = None,
    view: str = "summary",
    airline_view: bool = False,
):
    return report_service.findings(
        mark=mark, airline=airline, q=q, from_date=from_date,
        to_date=to_date, offset=offset, limit=limit, month=month, run_id=run_id, view=view,
        airline_view=airline_view,
    )


@app.get("/api/scorecard")
def scorecard(month: str | None = None, run_id: str | None = None):
    return report_service.scorecard(month, run_id)


@app.get("/api/insights")
def insights(month: str | None = None, run_id: str | None = None):
    return report_service.insights(month, run_id)


def _post_etl_run(month, run_id):
    return httpx.post(
        f"{config.ETL_BASE_URL}/runs",
        params={"month": month, "run_id": run_id},
        headers={"Authorization": f"Bearer {config.ETL_CONTROL_TOKEN}"},
        timeout=max(config.ETL_REQUEST_TIMEOUT_SECONDS, config.ETL_START_TIMEOUT_SECONDS + 5),
    )


@app.post("/api/runs")
def create_run(month: str, run_id: str, source: str = "hubnet"):
    if source != "hubnet":
        raise HTTPException(status_code=400, detail="Sumber API ini harus 'hubnet'.")
    if not config.SIMULATION_MODE:
        raise HTTPException(status_code=403, detail="Pemicu ETL hanya tersedia pada mode simulasi.")
    try:
        requested_month = parse_month(month)
    except ArgumentTypeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        canonical_id = str(UUID(run_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(status_code=422, detail="run_id harus berupa UUID.") from exc
    if not config.ETL_CONTROL_TOKEN:
        raise HTTPException(status_code=503, detail="Token layanan ETL belum dikonfigurasi.")
    try:
        response = _post_etl_run(requested_month.strftime("%Y-%m"), canonical_id)
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail=f"Status pemicu belum diketahui; periksa run_id {canonical_id}.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail="Layanan ETL tidak dapat dihubungi.") from exc
    if response.status_code in (200, 202):
        try:
            body = response.json()
        except ValueError as exc:
            raise HTTPException(status_code=502, detail="Layanan ETL mengembalikan respons yang tidak sah.") from exc
        if (not isinstance(body, dict)
                or body.get("run_id") != canonical_id
                or body.get("month") != requested_month.strftime("%Y-%m")
                or body.get("status") not in {"running", "ingested", "published", "superseded", "failed"}
                or not isinstance(body.get("running"), bool)):
            raise HTTPException(status_code=502, detail="Respons ETL tidak cocok dengan permintaan.")
        return JSONResponse(status_code=response.status_code, content=body)
    if response.status_code in (400, 401, 403, 409, 422, 503, 504):
        if response.status_code in (401, 403):
            raise HTTPException(status_code=503, detail="Autentikasi layanan ETL tidak tersedia.")
        if response.status_code == 409:
            raise HTTPException(status_code=409, detail="Run sedang berlangsung atau run_id tidak cocok.")
        if response.status_code == 422:
            raise HTTPException(status_code=422, detail="Parameter bulan atau run_id tidak sah.")
        raise HTTPException(status_code=response.status_code, detail="Layanan ETL menolak permintaan.")
    raise HTTPException(status_code=503, detail="Layanan ETL tidak tersedia.")


@app.get("/api/runs/status")
def run_status(month: str | None = None, run_id: str | None = None):
    return read.run_status(month, run_id)
