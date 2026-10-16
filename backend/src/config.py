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

DATA_FILE = Path(os.environ.get("DATA_FILE") or BACKEND_DIR / "data" / "dummy_passanger_airlines_export_202508.json")
RESULTS_DIR = Path(os.environ.get("RESULTS_DIR") or BACKEND_DIR / "results")
FRONTEND_DIR = REPO_DIR / "frontend"
SNAPSHOT_PATH = FRONTEND_DIR / "assets" / "js" / "dashboard-data.js"

# Versi bentuk hasil pemeriksaan dan snapshot. Naikkan saat bentuknya berubah
# supaya penjaga kesegaran startup tidak pernah menyajikan hasil bentuk lama.
# v3: penanda Isi "Valid" menuntut LENGKAP; nilai keempat "Tidak Dinilai";
#     metrik Kesesuaian/Kewajaran dihitung hanya dari rekaman yang dapat diperiksa.
# v4: tiap baris temuan membawa blok teknis (nilai kiriman apa adanya, kode
#     kebangsaan, identitas rekaman) dan rincian kiriman ganda; baris duplikat
#     ikut masuk daftar temuan supaya panelnya bisa dibuka.
SCHEMA_VERSI = 4

HUBNET_BASE_URL = os.environ.get("HUBNET_BASE_URL", "https://hubnet.kemenhub.go.id/backend/api")
HUBNET_USER = os.environ.get("HUBNET_USER", "")
HUBNET_PASS = os.environ.get("HUBNET_PASS", "")
