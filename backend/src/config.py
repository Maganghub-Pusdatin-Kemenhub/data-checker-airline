import hashlib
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
