from etl_trace import action

"""Insight otomatis: template tetap + seleksi if/elif atas angka run. Tanpa AI/LLM."""

TEMPLATES = {
    "umum": "{n:,} rekaman diperiksa: {lengkap:,} lengkap, {tidak_lengkap:,} tidak lengkap; isi {valid:,} valid, {sesuai:,} tidak sesuai, {wajar:,} warning.",
    "detail_kosong": "Rincian kebangsaan tidak lengkap pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "jarak_kosong": "Jarak penerbangan tidak lengkap pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "nat_salah": "Kode kebangsaan tidak sesuai standar ISO2 pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "duplikat": "{rows:,} baris duplikat (penerbangan tercatat lebih dari sekali); {share} di antaranya {airline}.",
    "jarak_nol": "Jarak 0 km dilaporkan pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "metrik": "Rincian skor: kelengkapan {kel}%, kesesuaian {ses}%, kewajaran {waj}%, keunikan {unik}%; skor {skor}%.",
}


def _pct_id(x):
    return f"{x:.1%}".replace(".", ",")


@action("domain.insights.build")
def build(df, F, metrics, scorecard):
    base = ~F["DUP"]
    n = int(base.sum())
    lengkap = int((F["LENGKAP"] & base).sum())
    valid = int(((F["ISI"] == "Valid") & base).sum())
    tidak_sesuai = int(((F["ISI"] == "Tidak Sesuai") & base).sum())
    warning = int(((F["ISI"] == "Warning") & base).sum())
    dup_rows = int(F["DUP"].sum())

    out = [TEMPLATES["umum"].format(
        n=n, lengkap=lengkap, tidak_lengkap=n - lengkap,
        valid=valid, sesuai=tidak_sesuai, wajar=warning)]

    for flag, tpl in [("MISS_DETAIL", "detail_kosong"),
                      ("MISS_DIST", "jarak_kosong"),
                      ("FORMAT_NAT", "nat_salah")]:
        m = F[flag] & base
        k = int(m.sum())
        if k:
            top = df.loc[m, "airlines_id"].value_counts()
            out.append(TEMPLATES[tpl].format(n=k, airline=top.index[0], m=int(top.iloc[0])))

    if dup_rows:
        top = df.loc[F["DUP"], "airlines_id"].value_counts()
        out.append(TEMPLATES["duplikat"].format(
            rows=dup_rows, share=_pct_id(top.iloc[0] / dup_rows), airline=top.index[0]))

    zero_dist = F["WARN_DIST_ZERO"] & base
    if zero_dist.any():
        top = df.loc[zero_dist, "airlines_id"].value_counts()
        out.append(TEMPLATES["jarak_nol"].format(
            n=int(zero_dist.sum()), airline=top.index[0], m=int(top.iloc[0])))

    out.append(TEMPLATES["metrik"].format(
        kel=metrics["kelengkapan"], ses=metrics["kesesuaian"], waj=metrics["kewajaran"],
        unik=metrics["keunikan"], skor=metrics["skor"]))
    return out
