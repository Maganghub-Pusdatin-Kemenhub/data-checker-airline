"""Pemeriksaan ulang untuk rentang tanggal dari berkas ekspor lokal."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd

import config
from domain import labels, spec_rules
from export.dashboard_data import build, write_snapshot
from ingest import file_loader
from services.check_service import run_check


def main(start=None, end=None):
    df = file_loader.load(config.DATA_FILE)
    if start:
        df = df[df["FLT_DATE"] >= pd.Timestamp(start)]
    if end:
        df = df[df["FLT_DATE"] <= pd.Timestamp(end)]
    # Rentang yang tidak memuat record ditolak dengan pesan jelas; hasil
    # pemeriksaan sebelumnya tidak diganti.
    if df.empty:
        raise SystemExit(
            f"Tidak ada record pada rentang {start or 'awal'} s.d. {end or 'akhir'}; "
            "hasil lama tidak diubah."
        )
    # filter duplikat dihitung ulang atas subset agar konsisten
    result = run_check(df=df, source="file:backfill")
    write_snapshot(build(result, {"periode": result["kpis"]["periode"], "sumber": "backfill berkas"}), config.SNAPSHOT_PATH)
    print(f"OK run #{result['run_id']}: {result['kpis']['total']:,} record ({start or 'awal'} s.d. {end or 'akhir'})")


if __name__ == "__main__":
    main(*sys.argv[1:3])
