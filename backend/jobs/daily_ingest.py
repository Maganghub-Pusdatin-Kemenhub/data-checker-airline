"""Pemeriksaan harian dari HUBNET. Membutuhkan kredensial di backend/.env."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import config
from export.dashboard_data import build, write_snapshot
from ingest import file_loader, hubnet_client
from services.check_service import run_check


def main(target=None):
    if not config.HUBNET_USER or not config.HUBNET_PASS:
        raise SystemExit("Kredensial HUBNET belum diisi di backend/.env (HUBNET_USER, HUBNET_PASS).")
    d = target or date.today().isoformat()
    records = hubnet_client.fetch_pax(d)
    # Normalisasi yang sama dengan jalur berkas, lalu tolak sumber yang tidak
    # bisa diperiksa sebelum run_check menulis apa pun.
    try:
        df = file_loader.periksa_siap_diperiksa(
            file_loader.normalize(records), asal=f"Respons HUBNET {d}"
        )
    except file_loader.SumberError as e:
        raise SystemExit(f"Pemeriksaan dibatalkan: {e} Hasil lama tidak diubah.")
    result = run_check(df=df, source=f"api:{d}")
    write_snapshot(build(result, {"periode": result["kpis"]["periode"], "sumber": f"HUBNET API {d}"}),
                   config.SNAPSHOT_PATH)
    print(f"OK run #{result['run_id']}: {result['kpis']['total']:,} record untuk {d}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
