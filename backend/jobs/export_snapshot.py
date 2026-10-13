"""Jalankan pemeriksaan penuh atas berkas data lokal, simpan hasil, tulis snapshot dasbor."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import config
from export.dashboard_data import build, snapshot_meta, write_snapshot
from services.check_service import run_check


def main():
    result = run_check(source="file")
    k = result["kpis"]
    path = write_snapshot(build(result, snapshot_meta(result)), config.SNAPSHOT_PATH)

    print(f"Record    : {k['total']:,}")
    print(f"Kelengkapan: Lengkap {k['lengkap']:,} | Tidak Lengkap {k['tidak_lengkap']:,}")
    print(f"Isi        : Valid {k['valid']:,} | Tidak Sesuai {k['tidak_sesuai']:,} | Warning {k['warning']:,}")
    print(f"Duplikat  : {k['duplikat']:,} baris")
    print(f"Pax       : {k['pax']:,}")
    print(f"Metrik    : {result['metrics']}")
    print(f"Temuan    : {k['total_findings']:,} (snapshot memuat {len(result['findings_sample'])} baris contoh)")
    print(f"Insight   : {len(result['insights'])} kalimat")
    print(f"Hasil JSON : {result['results_file']}")
    print(f"Snapshot  : {path}")


if __name__ == "__main__":
    main()
