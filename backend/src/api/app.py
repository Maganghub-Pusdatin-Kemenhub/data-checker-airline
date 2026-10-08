from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

import config
from services import report_service

app = FastAPI(title="Data Checker Airline API", version="1.0")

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


@app.get("/api/findings")
def findings(status: str | None = None, airline: str | None = None, limit: int = 200):
    return report_service.findings(status=status, airline=airline, limit=limit)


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
