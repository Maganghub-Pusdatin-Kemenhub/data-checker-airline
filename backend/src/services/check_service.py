from datetime import datetime
from pathlib import Path
import threading

import config
import storage
from ingest import file_loader
from pipeline import reports, rows

# Kemajuan pemeriksaan yang sedang berjalan, dibaca lewat GET /api/runs/status.
# pct hanya bergerak saat satu tahap selesai; bobot tahap tetap dan dinyatakan
# pada panggilan _progress (memuat 0, aturan 15, label 45, skor 55, temuan 70,
# insight 85, simpan 90, selesai 100). Tidak ada persen buatan.
RUN_STATE = {"running": False, "pct": 0, "fase": "", "run_id": None, "error": None}
_LOCK = threading.Lock()


def _progress(fase, pct):
    with _LOCK:
        RUN_STATE.update(fase=fase, pct=pct)


def status():
    """Salinan RUN_STATE untuk API (bebas balapan baca/tulis)."""
    with _LOCK:
        return dict(RUN_STATE)


def begin_run():
    """Tandai pemeriksaan mulai; False bila masih ada yang berjalan."""
    with _LOCK:
        if RUN_STATE["running"]:
            return False
        RUN_STATE.update(running=True, pct=0, fase="Memuat berkas ekspor",
                         run_id=None, error=None)
        return True


def end_run(run_id=None, error=None):
    with _LOCK:
        RUN_STATE.update(running=False, run_id=run_id, error=error,
                         fase="Selesai" if error is None else "Gagal",
                         pct=100 if error is None else RUN_STATE["pct"])


def run_check(data_path=None, df=None, source="file"):
    started = datetime.now().isoformat(timespec="seconds")
    try:
        if df is None:
            _progress("Memuat berkas ekspor", 0)
            df = file_loader.load(data_path or config.DATA_FILE)
        checked = rows.build(df, progress=_progress)
        report = reports.build(checked, progress=_progress)

        # Catatan berkas sumber untuk penjaga kesegaran startup (hanya untuk
        # sumber berkas; sumber API mengurus kesegarannya sendiri nanti).
        sumber_meta = None
        if source == "file":
            p = Path(data_path or config.DATA_FILE)
            if p.exists():
                st = p.stat()
                sumber_meta = {"file": p.name, "mtime_ns": st.st_mtime_ns, "size": st.st_size}
        result = {
            "run_id": datetime.now().strftime("run-%Y%m%dT%H%M%S"),
            "started": started,
            "source": source,
            "schema": config.SCHEMA_VERSI,
            "cap": config.cap_bentuk(),
            "sumber_meta": sumber_meta,
            **report,
        }
        _progress("Menyimpan hasil", 90)
        storage.save_result(result)
        return result
    except Exception as e:
        with _LOCK:
            RUN_STATE.update(fase="Gagal", error=str(e))
        raise
