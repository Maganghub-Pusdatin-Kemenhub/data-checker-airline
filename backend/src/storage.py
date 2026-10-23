"""Penyimpanan hasil pemeriksaan: berkas JSON di backend/results/, tanpa basis data."""

import json
import os
from pathlib import Path
import tempfile

import config


def _write_json_atomic(path, value):
    """Tulis JSON utuh, lalu ganti tujuan dengan rename atomik satu direktori."""
    path = Path(path)
    payload = json.dumps(value, ensure_ascii=False, indent=1)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temp_path = Path(temporary.name)
            temporary.write(payload)
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass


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
    history["valid_rows"] = result.get("valid_sample", [])
    _write_json_atomic(path, history)
    _write_json_atomic(Path(config.RESULTS_DIR) / "latest.json", result)
    return path


_LATEST_CACHE = {"key": None, "run": None}


def load_latest():
    """Muat hasil pemeriksaan terakhir (latest.json); None bila belum ada.

    Hasilnya di-cache memori dengan kunci mtime: latest.json membesar setelah
    daftar Valid ikut disimpan, dan membaca ulang seluruh berkas per permintaan
    API membuat klik halaman temuan terasa lambat. Mtime berubah tiap run,
    jadi cache selalu segar. Balikan dibagi antar pemanggil dan hanya dibaca.
    """
    p = Path(config.RESULTS_DIR) / "latest.json"
    if not p.exists():
        return None
    key = (str(p), p.stat().st_mtime_ns)
    if _LATEST_CACHE["key"] != key:
        _LATEST_CACHE["run"] = json.loads(p.read_text(encoding="utf-8"))
        _LATEST_CACHE["key"] = key
    return _LATEST_CACHE["run"]
