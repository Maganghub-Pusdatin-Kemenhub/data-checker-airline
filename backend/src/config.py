from datetime import date, datetime
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

# --- PATHS & DEFAULTS ---

SRC_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SRC_DIR.parent
DATA_DIR = BACKEND_DIR / "data"
STANDARD_EXPORT_2026_08_NAME = "hubnet_2026-08.json"
SCHEMA_VERSION = 5

DATA_FILE = DATA_DIR / STANDARD_EXPORT_2026_08_NAME
RESULTS_DIR = BACKEND_DIR / "results"
HUBNET_BASE_URL = "https://hubnet.kemenhub.go.id/backend/api"
HUBNET_USER = ""
HUBNET_PASS = ""
SIMULATION_MODE = False
FRONTEND_ORIGINS = ["http://localhost:8080", "http://127.0.0.1:8080"]
ETL_BASE_URL = "http://127.0.0.1:8001"
ETL_CONTROL_TOKEN = ""
_env_loaded = False


# --- ENV & PARSING HELPERS ---

# Function to load backend/.env into os.environ and optionally refresh runtime settings, because imports must be side-effect free
def load_env(*, refresh: bool = False) -> None:
    global _env_loaded
    if not _env_loaded:
        env = BACKEND_DIR / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())
        _env_loaded = True

    if not refresh:
        return

    raw_sim = os.environ.get("SIMULATION_MODE")
    if raw_sim is None:
        sim_mode = False
    elif raw_sim.strip().lower() in {"1", "true", "yes", "on"}:
        sim_mode = True
    elif raw_sim.strip().lower() in {"0", "false", "no", "off", ""}:
        sim_mode = False
    else:
        raise ValueError("SIMULATION_MODE must be true/false, 1/0, yes/no, or on/off.")

    raw_origins = os.environ.get("FRONTEND_ORIGINS")
    origins: list[str] = ["http://localhost:8080", "http://127.0.0.1:8080"]
    if raw_origins is not None:
        origins = []
        for item in raw_origins.split(","):
            cleaned = item.strip().rstrip("/")
            if not cleaned:
                continue
            parts = urlsplit(cleaned)
            if parts.scheme not in {"http", "https"} or not parts.netloc or parts.path:
                raise ValueError(f"Invalid origin in FRONTEND_ORIGINS: {cleaned!r}")
            origins.append(f"{parts.scheme}://{parts.netloc}")

    globals().update({
        "DATA_FILE": Path(os.environ.get("DATA_FILE") or DATA_DIR / STANDARD_EXPORT_2026_08_NAME),
        "RESULTS_DIR": Path(os.environ.get("RESULTS_DIR") or BACKEND_DIR / "results"),
        "HUBNET_BASE_URL": os.environ.get("HUBNET_BASE_URL", "https://hubnet.kemenhub.go.id/backend/api"),
        "HUBNET_USER": os.environ.get("HUBNET_USER", ""),
        "HUBNET_PASS": os.environ.get("HUBNET_PASS", ""),
        "SIMULATION_MODE": sim_mode,
        "FRONTEND_ORIGINS": origins,
        "ETL_BASE_URL": os.environ.get("ETL_BASE_URL", "http://127.0.0.1:8001").rstrip("/"),
        "ETL_CONTROL_TOKEN": os.environ.get("ETL_CONTROL_TOKEN", ""),
    })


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
