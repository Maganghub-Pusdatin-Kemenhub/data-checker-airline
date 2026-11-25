from typing import Any

import pandas as pd

from etl_trace import span

# --- TEMPLATES ---

TEMPLATES = {
    "umum": "{n:,} rekaman diperiksa: {lengkap:,} lengkap, {tidak_lengkap:,} tidak lengkap; isi {valid:,} valid, {sesuai:,} tidak sesuai, {wajar:,} warning.",
    "detail_kosong": "Rincian kebangsaan tidak lengkap pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "jarak_kosong": "Jarak penerbangan tidak lengkap pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "nat_salah": "Kode kebangsaan tidak sesuai standar ISO2 pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "duplikat": "{rows:,} baris duplikat (penerbangan tercatat lebih dari sekali); {share} di antaranya {airline}.",
    "jarak_nol": "Jarak 0 km dilaporkan pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "metrik": "Rincian skor: kelengkapan {kel}%, kesesuaian {ses}%, kewajaran {waj}%, keunikan {unik}%; skor {skor}%.",
}


# --- INSIGHTS ---

# Function to summarize top data-quality findings as Indonesian sentences, because overview cards show readable highlights
def build(flights: pd.DataFrame, flags: pd.DataFrame, metrics: dict[str, Any], _scorecard: object) -> list[str]:
    with span("checker.insights.build"):     # track insight generation time
        # Exclude duplicates from base counts so repeated rows don't skew airline proportions
        base = ~flags["DUP"]
        total_base = int(base.sum())
        complete = int((flags["LENGKAP"] & base).sum())
        valid = int(((flags["ISI"] == "Valid") & base).sum())
        non_conforming = int(((flags["ISI"] == "Tidak Sesuai") & base).sum())
        warning = int(((flags["ISI"] == "Warning") & base).sum())
        dup_rows = int(flags["DUP"].sum())

        lines = [TEMPLATES["umum"].format(
            n=total_base, lengkap=complete, tidak_lengkap=total_base - complete,
            valid=valid, sesuai=non_conforming, wajar=warning,
        )]

        # This part highlights the top offending airline for each major defect category
        for flag, template_key in (
            ("MISS_DETAIL", "detail_kosong"),
            ("MISS_DIST", "jarak_kosong"),
            ("FORMAT_NAT", "nat_salah"),
        ):
            mask = flags[flag] & base
            count = int(mask.sum())
            if count:
                top = flights.loc[mask, "airlines_id"].value_counts()
                lines.append(TEMPLATES[template_key].format(n=count, airline=top.index[0], m=int(top.iloc[0])))

        if dup_rows:
            top = flights.loc[flags["DUP"], "airlines_id"].value_counts()
            share = f"{top.iloc[0] / dup_rows:.1%}".replace(".", ",")  # Indonesian decimal comma
            lines.append(TEMPLATES["duplikat"].format(rows=dup_rows, share=share, airline=top.index[0]))

        zero_dist = flags["WARN_DIST_ZERO"] & base
        if zero_dist.any():
            top = flights.loc[zero_dist, "airlines_id"].value_counts()
            lines.append(TEMPLATES["jarak_nol"].format(
                n=int(zero_dist.sum()), airline=top.index[0], m=int(top.iloc[0]),
            ))

        lines.append(TEMPLATES["metrik"].format(
            kel=metrics["kelengkapan"], ses=metrics["kesesuaian"], waj=metrics["kewajaran"],
            unik=metrics["keunikan"], skor=metrics["skor"],
        ))
        return lines
