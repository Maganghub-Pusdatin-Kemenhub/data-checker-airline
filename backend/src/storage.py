"""Penyimpanan hasil pemeriksaan: berkas JSON di backend/results/, tanpa basis data."""

import json
from pathlib import Path

import config


def save_result(result):
    """Simpan hasil pemeriksaan.

    latest.json menyimpan daftar temuan LENGKAP karena itu yang dipakai API untuk
    menghalaman Detail Temuan. Berkas riwayat per run cukup menyimpan sampel:
    riwayat hanya untuk audit, dan 27.119 baris temuan (~5 MB) per run hanya
    menggumpal disk di backend/results/runs/ (yang memang gitignore).
    """
    run_dir = Path(config.RESULTS_DIR) / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / f"{result['run_id']}.json"
    # results_file diisi sebelum serialisasi supaya ikut tersimpan di kedua berkas.
    result["results_file"] = str(path)
    history = dict(result)
    history["findings"] = result.get("findings_sample", result.get("findings", []))
    path.write_text(json.dumps(history, ensure_ascii=False, indent=1), encoding="utf-8")
    (Path(config.RESULTS_DIR) / "latest.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return path


def load_latest():
    """Muat hasil pemeriksaan terakhir (latest.json); None bila belum ada."""
    p = Path(config.RESULTS_DIR) / "latest.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))
