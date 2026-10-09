import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

import config
from services import report_service


def _build_data_on_startup():
    """Server selalu membangun data sebelum melayani: tanpa hasil ada = tanpa NaN."""
    logger = logging.getLogger("uvicorn.error")
    if not Path(config.DATA_FILE).exists():
        raise SystemExit(
            f"Berkas data tidak ditemukan: {config.DATA_FILE}\n"
            "Letakkan berkas ekspor JSON di backend/data/ atau arahkan DATA_FILE di backend/.env,"
            " lalu jalankan server lagi."
        )
    from services.check_service import run_check
    from export.dashboard_data import build, snapshot_meta, write_snapshot

    result = run_check(source="startup")
    write_snapshot(build(result, snapshot_meta(result)), config.SNAPSHOT_PATH)
    k = result["kpis"]
    logger.info(f"Data dibangun saat startup (run {result['run_id']}): "
                f"{k['total']:,} record, {k['valid']:,} valid, skor {result['metrics']['skor']}%.")


@asynccontextmanager
async def lifespan(app):
    _build_data_on_startup()
    yield


app = FastAPI(title="Data Checker Airline API", version="1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/kpis")
def kpis():
    return report_service.kpis()


@app.get("/api/metrics")
def metrics():
    return report_service.metrics()


@app.get("/api/trends")
def trends(period: str = "day"):
    return report_service.trends(period)


@app.get("/api/daily")
def daily(airline: str | None = None):
    return report_service.daily_by_airline(airline)


@app.get("/api/findings")
def findings(
    status: str | None = None,
    airline: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    offset: int = 0,
    limit: int = 25,
):
    return report_service.findings(
        status=status, airline=airline, from_date=from_date,
        to_date=to_date, offset=offset, limit=limit,
    )


@app.get("/api/scorecard")
def scorecard():
    return report_service.scorecard()


@app.get("/api/insights")
def insights():
    return report_service.insights()


@app.get("/api/runs/latest")
def latest_run():
    return report_service.latest_run() or {}


@app.post("/api/runs")
def create_run(source: str = "file"):
    from services.check_service import run_check

    if source != "file":
        return {"error": "Sumber selain 'file' membutuhkan kredensial HUBNET dan belum diaktifkan."}
    result = run_check(source=source)
    return {"run_id": result["run_id"], "kpis": result["kpis"]}


# Frontend dilayani dari URL yang sama (taruh terakhir agar /api menang)
app.mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend")
