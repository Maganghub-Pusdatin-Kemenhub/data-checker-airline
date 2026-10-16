from datetime import datetime
from pathlib import Path
import threading

import config
import pandas as pd
import storage
from domain import findings as findings_mod
from domain import insights as insights_mod
from domain import labels
from domain import scorecard as scorecard_mod
from domain import spec_rules
from ingest import file_loader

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
        _progress("Memeriksa aturan spesifikasi", 15)
        F, nat = spec_rules.evaluate(df)
        _progress("Pelabelan record", 45)
        F = labels.classify(F)
        F["DUP"] = labels.duplicate_mask(df)
        _progress("Menghitung skor dan tren", 55)
        sc = scorecard_mod.build(df, F, nat)
        metrics = scorecard_mod.global_metrics(df, F)
        daily = scorecard_mod.daily(df, F)
        daily_by_airline = scorecard_mod.daily_by_airline(df, F)
        _progress("Menyusun temuan", 70)
        finds, finds_by_airline = findings_mod.build(df, F, nat)
        valid_rows = findings_mod.build_valid(df, F, nat)
        _progress("Menyusun insight", 85)
        insights = insights_mod.build(df, F, metrics, sc)

        _progress("Menyimpan hasil", 90)
        base = ~F["DUP"]
        kpis = {
            "total": int(len(df)),
            "base": int(base.sum()),
            "lengkap": int((F["LENGKAP"] & base).sum()),
            "tidak_lengkap": int((~F["LENGKAP"] & base).sum()),
            "valid": int(((F["ISI"] == "Valid") & base).sum()),
            "tidak_sesuai": int(((F["ISI"] == "Tidak Sesuai") & base).sum()),
            "warning": int(((F["ISI"] == "Warning") & base).sum()),
            "duplikat": int(F["DUP"].sum()),
            "pax": int(df["PASSENGER_N"].sum()),
            "periode": f"{df['FLT_DATE'].min():%Y-%m}",
            "total_findings": int(((~F["LENGKAP"]) | (F["ISI"] != "Valid") | F["DUP"]).sum()),
        }

        # flag_counts dan nationality_top berupa kontainer utuh: dilewatkan
        # tanpa pengecekan NaN per angka.
        def _bersih(v):
            if isinstance(v, (dict, list)):
                return v
            return None if pd.isna(v) else v

        sc_rows = [{k: _bersih(v) for k, v in r.items()} for r in sc.to_dict("records")]

        # Stempel isi data: waktu pengiriman terakhir yang benar-benar ada di
        # rekaman (ref_id, Unix ms), bukan mtime berkas. Sama persis di copy
        # file mana pun, jadi artifact hasil build tetap deterministik.
        if "ref_id" in df.columns and pd.to_numeric(df["ref_id"], errors="coerce").notna().any():
            cap = pd.to_datetime(int(pd.to_numeric(df["ref_id"], errors="coerce").max()),
                                 unit="ms", utc=True)
            sumber_stempel = cap.strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            sumber_stempel = ""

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
            "sumber_stempel": sumber_stempel,
            "sumber_meta": sumber_meta,
            "kpis": kpis,
            "metrics": metrics,
            "daily": daily,
            "daily_by_airline": daily_by_airline,
            "scorecard": sc_rows,
            # Daftar lengkap (latest.json + halaman API) dan sampel ringan
            # (berkas riwayat + snapshot yang di-commit) disimpan terpisah.
            "findings": finds,
            "findings_sample": findings_mod.sample(finds),
            "findings_total_by_airline": finds_by_airline,
            # Tab Valid menelusuri baris bersih: daftar penuh untuk latest.json
            # dan halaman API, sampel ringan untuk riwayat dan snapshot.
            "valid_rows": valid_rows,
            "valid_sample": findings_mod.sample(valid_rows),
            "insights": insights,
        }
        storage.save_result(result)
        return result
    except Exception as e:
        with _LOCK:
            RUN_STATE.update(fase="Gagal", error=str(e))
        raise
