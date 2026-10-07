"""Jalankan pemeriksaan penuh atas berkas data lokal, simpan hasil, tulis snapshot dasbor."""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import config
from export.dashboard_data import build, write_snapshot
from services.check_service import run_check


def main():
    result = run_check(source="file")
    k = result["kpis"]
    meta = {
        "periode": k["periode"],
        "sumber": "berkas ekspor HUBNET",
        "digenerate": datetime.now().isoformat(timespec="seconds"),
    }
    path = write_snapshot(build(result, meta), config.SNAPSHOT_PATH)

    print(f"Record    : {k['total']:,}")
    print(f"Valid     : {k['valid']:,}")
    print(f"Warning   : {k['warning']:,} (di luar Invalid; termasuk Invalid: {k['warning_incl_invalid']:,})")
    print(f"Invalid   : {k['invalid']:,}")
    print(f"Duplikat  : {k['duplikat']:,} baris")
    print(f"Pax       : {k['pax']:,}")
    print(f"Metrik    : {result['metrics']}")
    print(f"Temuan    : {len(result['findings'])} ditampilkan dari {k['total_findings']:,}")
    print(f"Insight   : {len(result['insights'])} kalimat")
    print(f"Hasil JSON : {result['results_file']}")
    print(f"Snapshot  : {path}")


if __name__ == "__main__":
    main()
