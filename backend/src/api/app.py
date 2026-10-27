from argparse import ArgumentTypeError

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
import mysql.connector
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

import config
from db import read, write
from services import report_service
import worker


app = FastAPI(title="Data Checker Airline API", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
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


@app.exception_handler(read.InvalidQuery)
async def invalid(request, exc):
    return JSONResponse(status_code=422, content={"detail": "Parameter tidak sah; periksa bulan dan versi."})


@app.exception_handler(mysql.connector.Error)
async def unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": "MySQL tidak tersedia. Tidak ada sumber pengganti."})


@app.get("/api/months")
def months():
    return read.months()


@app.get("/api/overview")
def overview(month: str, run_id: str | None = None):
    return read.overview(month, run_id)


@app.get("/api/flights/{row_no}")
def flight(row_no: int, month: str, run_id: str):
    return read.flight(row_no, month, run_id)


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
):
    return report_service.findings(
        mark=mark, airline=airline, q=q, from_date=from_date,
        to_date=to_date, offset=offset, limit=limit, month=month, run_id=run_id, view=view,
    )


@app.get("/api/scorecard")
def scorecard(month: str | None = None, run_id: str | None = None):
    return report_service.scorecard(month, run_id)


@app.get("/api/insights")
def insights(month: str | None = None, run_id: str | None = None):
    return report_service.insights(month, run_id)


@app.post("/api/runs")
def create_run(month: str, source: str = "hubnet"):
    if source != "hubnet":
        raise HTTPException(status_code=400, detail="Sumber API ini harus 'hubnet'.")
    try:
        requested_month = worker.parse_month(month)
    except ArgumentTypeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        run_id = worker.invoke(requested_month)
    except write.WorkerBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Worker gagal; periksa status run di MySQL.") from exc
    return {"run_id": run_id, "kpis": report_service.kpis(month, run_id)}


@app.get("/api/runs/status")
def run_status(month: str | None = None):
    return read.run_status(month) if month else read.run_status()


# Frontend dilayani dari URL yang sama (taruh terakhir agar /api menang)
app.mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend")
