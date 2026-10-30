import hashlib
import math
import os
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SRC_DIR.parent
REPO_DIR = BACKEND_DIR.parent


def _load_env_file():
    env = BACKEND_DIR / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_env_file()


def _env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"{name} must be true/false, 1/0, yes/no, or on/off.")


def _env_port(name, default):
    value = int(os.environ.get(name, str(default)))
    if not 1 <= value <= 65535:
        raise ValueError(f"{name} must be between 1 and 65535.")
    return value


def _env_seconds(name, default):
    value = float(os.environ.get(name, str(default)))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite number greater than zero.")
    return value


def _env_origins():
    raw = os.environ.get("FRONTEND_ORIGINS")
    if raw is None:
        return ["http://localhost:8080", "http://127.0.0.1:8080"]
    origins = [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]
    if "*" in origins:
        raise ValueError("FRONTEND_ORIGINS must list explicit origins; '*' is not allowed.")
    return origins

DATA_FILE = Path(os.environ.get("DATA_FILE") or BACKEND_DIR / "data" / "dummy_passanger_airlines_export_202508.json")
RESULTS_DIR = Path(os.environ.get("RESULTS_DIR") or BACKEND_DIR / "results")
FRONTEND_DIR = REPO_DIR / "frontend"
# Hasil generate lokal (diabaikan git); berkas contoh di dashboard-data.js dibekukan.
SNAPSHOT_PATH = FRONTEND_DIR / "assets" / "js" / "dashboard-data.local.js"

# Label bentuk hasil pemeriksaan dan snapshot, untuk dibaca manusia.
# Penjaga kesegaran startup tidak memakai angka ini; lihat cap_bentuk().
# v3: penanda Isi "Valid" menuntut LENGKAP; nilai keempat "Tidak Dinilai";
#     metrik Kesesuaian/Kewajaran dihitung hanya dari rekaman yang dapat diperiksa.
# v4: tiap baris temuan membawa blok teknis (nilai kiriman apa adanya, kode
#     kebangsaan, identitas rekaman) dan rincian kiriman ganda; baris duplikat
#     ikut masuk daftar temuan supaya panelnya bisa dibuka.
# v5: metrik menyimpan pembilang dan penyebut per kelompok agar agregasi skor
#     memakai jumlah rekaman yang benar-benar dapat diperiksa.
SCHEMA_VERSI = 5


def cap_bentuk():
    """Sidik jari masukan: isi berkas data + seluruh kode backend + requirements.

    Penjaga kesegaran startup menyajikan hasil lama hanya bila masukan yang
    menghasilkannya identik; tidak ada angka yang perlu diingat manusia.
    """
    h = hashlib.sha256()
    for p in sorted(SRC_DIR.rglob("*.py"), key=lambda x: x.as_posix()):
        h.update(p.relative_to(SRC_DIR).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    req = BACKEND_DIR / "requirements.txt"
    if req.exists():
        h.update(b"requirements.txt\0")
        h.update(req.read_bytes())
        h.update(b"\0")
    h.update(b"data\0")
    if DATA_FILE.exists():
        with open(DATA_FILE, "rb") as f:
            for bagian in iter(lambda: f.read(1 << 20), b""):
                h.update(bagian)
    return h.hexdigest()


HUBNET_BASE_URL = os.environ.get("HUBNET_BASE_URL", "https://hubnet.kemenhub.go.id/backend/api")
HUBNET_USER = os.environ.get("HUBNET_USER", "")
HUBNET_PASS = os.environ.get("HUBNET_PASS", "")

# Browser-triggered ETL is explicitly simulation-only. The ETL control token is
# shared only between backend services; it is never included in frontend data.
SIMULATION_MODE = _env_bool("SIMULATION_MODE", False)
FRONTEND_ORIGINS = _env_origins()
ETL_BASE_URL = os.environ.get("ETL_BASE_URL", "http://127.0.0.1:8001").rstrip("/")
ETL_CONTROL_TOKEN = os.environ.get("ETL_CONTROL_TOKEN", "")
ETL_LISTEN_HOST = os.environ.get("ETL_LISTEN_HOST", "127.0.0.1")
ETL_LISTEN_PORT = _env_port("ETL_LISTEN_PORT", 8001)
ETL_START_TIMEOUT_SECONDS = _env_seconds("ETL_START_TIMEOUT_SECONDS", 20)
ETL_REQUEST_TIMEOUT_SECONDS = _env_seconds("ETL_REQUEST_TIMEOUT_SECONDS", 30)
ETL_POLL_INTERVAL_SECONDS = _env_seconds("ETL_POLL_INTERVAL_SECONDS", 1)
ETL_RUN_TIMEOUT_SECONDS = _env_seconds("ETL_RUN_TIMEOUT_SECONDS", 3600)
