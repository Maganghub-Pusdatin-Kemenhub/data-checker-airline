import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

import config
from services import report_service


def _build_data_on_startup():
    """Bangun data sebelum melayani, kecuali hasil lama masih segar.

    Sejak rilis taksonomi: bila latest.json ada, versi skemanya cocok, dan
    catatan berkas sumber (mtime + ukuran) masih sama, build dilewati dan
    server langsung melayani hasil lama. Berkas data hilang tetap menolak
    start; tanpa hasil sama sekali tetap build wajib. Pemeriksaan memakai
    mtime hanya sebagai deteksi perubahan berkas; identitas keluaran tetap
    stempel isi data (sumber_stempel).
    """
    logger = logging.getLogger("uvicorn.error")
    if not Path(config.DATA_FILE).exists():
        raise SystemExit(
            f"Berkas data tidak ditemukan: {config.DATA_FILE}\n"
            "Letakkan berkas ekspor JSON di backend/data/ atau arahkan DATA_FILE di backend/.env,"
            " lalu jalankan server lagi."
        )
    from storage import load_latest
    from services.check_service import run_check
    from export.dashboard_data import build, snapshot_meta, write_snapshot

    lama = load_latest()
    if lama and lama.get("schema") == config.SCHEMA_VERSI and lama.get("sumber_meta"):
        st = Path(config.DATA_FILE).stat()
        catatan = lama["sumber_meta"]
        if catatan.get("file") == Path(config.DATA_FILE).name \
                and catatan.get("mtime_ns") == st.st_mtime_ns \
                and catatan.get("size") == st.st_size:
            logger.info("Berkas data tidak berubah dan skema cocok; melewati build startup.")
            return

    result = run_check(source="startup")
    write_snapshot(build(result, snapshot_meta(result)), config.SNAPSHOT_PATH)
    k = result["kpis"]
    logger.info(f"Data dibangun saat startup (run {result['run_id']}): "
                f"{k['total']:,} record, skor {result['metrics']['skor']}%.")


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
    mark: str | None = None,
    airline: str | None = None,
    q: str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    offset: int = 0,
    limit: int = 25,
):
    return report_service.findings(
        mark=mark, airline=airline, q=q, from_date=from_date,
        to_date=to_date, offset=offset, limit=limit,
    )


@app.get("/api/scorecard")
def scorecard():
    return report_service.scorecard()


@app.get("/api/insights")
def insights():
    return report_service.insights()


@app.post("/api/runs")
def create_run(source: str = "file"):
    from services import check_service

    if source != "file":
        raise HTTPException(
            status_code=400,
            detail="Sumber selain 'file' membutuhkan kredensial HUBNET dan belum diaktifkan.",
        )
    if not check_service.begin_run():
        raise HTTPException(status_code=409, detail="Pemeriksaan sedang berjalan.")
    try:
        result = check_service.run_check(source=source)
    except Exception as e:
        check_service.end_run(error=str(e))
        raise
    check_service.end_run(run_id=result["run_id"])
    return {"run_id": result["run_id"], "kpis": result["kpis"]}


@app.get("/api/runs/status")
def run_status():
    from services import check_service

    return check_service.status()


# Frontend dilayani dari URL yang sama (taruh terakhir agar /api menang)
app.mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend")
