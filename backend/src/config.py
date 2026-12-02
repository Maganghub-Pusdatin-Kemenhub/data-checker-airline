from datetime import date, datetime
import math
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit
from uuid import UUID

# Agar bisa nemu folder backend no matter where you are
SRC_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SRC_DIR.parent


# --- ENV & PARSING HELPERS ---

# Function to seed os.environ from backend/.env, because local runs omit exported shell variables
def _load_env_file() -> None:
    env = BACKEND_DIR / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())  # keep explicit process env ahead of .env


_load_env_file()


# Function to parse strict boolean env vars, because silent truthy defaults hide typos
def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off", ""}:
        return False
    raise ValueError(f"{name} must be true/false, 1/0, yes/no, or on/off.")


# Function to validate TCP port env vars, because out-of-range ports fail late at bind time
def _env_port(name: str, default: int) -> int:
    value = int(os.environ.get(name, str(default)))
    if not 1 <= value <= 65535:
        raise ValueError(f"{name} must be between 1 and 65535.")
    return value


# Function to validate positive finite duration env vars, because timeouts cannot be zero or NaN
def _env_seconds(name: str, default: float) -> float:
    value = float(os.environ.get(name, str(default)))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite number greater than zero.")
    return value


# Function to parse and validate CORS origins, because malformed URLs or '*' break browser access
def _env_origins() -> list[str]:
    raw = os.environ.get("FRONTEND_ORIGINS")
    if raw is None:
        return ["http://localhost:8080", "http://127.0.0.1:8080"]

    origins: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip().rstrip("/")
        if not cleaned:
            continue
        parts = urlsplit(cleaned)
        if parts.scheme not in {"http", "https"} or not parts.netloc or parts.path:
            raise ValueError(f"Invalid origin in FRONTEND_ORIGINS: {cleaned!r}")
        origins.append(f"{parts.scheme}://{parts.netloc}")
    return origins


# Function to normalize month strings or dates to the first day of month, because all partitions use YYYY-MM-01
def parse_month(value: object) -> date:
    if isinstance(value, str):
        try:
            parsed = datetime.strptime(value, "%Y-%m").date()
        except ValueError as exc:
            raise ValueError("Gunakan bulan YYYY-MM, misalnya 2026-08.") from exc
        if parsed.strftime("%Y-%m") != value:
            raise ValueError("Gunakan bulan YYYY-MM, misalnya 2026-08.")
        return parsed

    if isinstance(value, datetime):
        parsed = value.date()
    elif isinstance(value, date):
        parsed = value
    else:
        raise ValueError("Gunakan bulan YYYY-MM, misalnya 2026-08.")

    if parsed.day != 1:
        raise ValueError("Bulan harus tanggal pertama pada bulan yang diminta.")
    return parsed


# Function to canonicalize UUID strings, because run_id comparisons assume lowercase hyphenated UUIDs
def parse_run_id(value: object) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("run_id harus berupa UUID.") from exc


# --- RUNTIME SETTINGS ---

DATA_DIR = BACKEND_DIR / "data"
LEGACY_EXPORT_202508_NAME = "dummy_passanger_airlines_export_202508.json"
STANDARD_EXPORT_2026_08_NAME = "hubnet_2026-08.json"


# Function to copy legacy 202508 and simulation_* exports to hubnet_YYYY-MM.json, because teammates may still have old names
def ensure_standard_export_name(data_dir: Path | None = None) -> list[Path]:
    target_dir = data_dir or DATA_DIR
    if not target_dir.is_dir():
        return []

    pairs = [(target_dir / LEGACY_EXPORT_202508_NAME, target_dir / STANDARD_EXPORT_2026_08_NAME)]
    for legacy_sim in sorted(target_dir.glob("simulation_*.json")):
        standard_name = "hubnet_" + legacy_sim.name.removeprefix("simulation_")
        pairs.append((legacy_sim, target_dir / standard_name))

    copied: list[Path] = []
    for legacy_path, standard_path in pairs:
        if standard_path.is_file() or not legacy_path.is_file():
            continue                              # keep existing standardized files and ignore missing sources
        try:
            shutil.copy2(legacy_path, standard_path)   # keep the legacy file intact while standardizing the name
        except OSError as exc:
            print(f"Warning: gagal menyalin {legacy_path} ke {standard_path}: {exc}")
            continue
        print(f"Migrasi nama ekspor: menyalin {legacy_path.name} ke {standard_path.name}")
        copied.append(standard_path)

    return copied


DATA_FILE = Path(os.environ.get("DATA_FILE") or DATA_DIR / STANDARD_EXPORT_2026_08_NAME)
RESULTS_DIR = Path(os.environ.get("RESULTS_DIR") or BACKEND_DIR / "results")
SCHEMA_VERSION = 5

HUBNET_BASE_URL = os.environ.get("HUBNET_BASE_URL", "https://hubnet.kemenhub.go.id/backend/api") # Kita belum punya akses
HUBNET_USER = os.environ.get("HUBNET_USER", "")
HUBNET_PASS = os.environ.get("HUBNET_PASS", "")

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
