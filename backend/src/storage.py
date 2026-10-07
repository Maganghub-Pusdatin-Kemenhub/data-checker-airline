"""Penyimpanan hasil pemeriksaan: berkas JSON di backend/results/, tanpa basis data."""

import json
import shutil
from pathlib import Path

import config


def save_result(result):
    """Simpan satu hasil pemeriksaan penuh; perbarui latest.json. Kembalikan path berkas."""
    run_dir = Path(config.RESULTS_DIR) / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / f"{result['run_id']}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.copyfile(path, Path(config.RESULTS_DIR) / "latest.json")
    return path


def load_latest():
    """Muat hasil pemeriksaan terakhir (latest.json); None bila belum ada."""
    p = Path(config.RESULTS_DIR) / "latest.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))
