"""Insight otomatis: template tetap + seleksi if/elif atas angka run. Tanpa AI/LLM."""

TEMPLATES = {
    "umum": "{valid:,} dari {n:,} record valid ({p_valid}); {warn:,} perlu perbaikan kelengkapan; {inv:,} memuat nilai mustahil.",
    "detail_kosong": "Rincian kebangsaan tidak lengkap pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "jarak_kosong": "Jarak penerbangan tidak lengkap pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "nat_salah": "Kode kebangsaan tidak sesuai standar ISO2 pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "duplikat": "{rows:,} baris duplikat (penerbangan tercatat lebih dari sekali); {share} di antaranya {airline}.",
    "jarak_nol": "Jarak 0 km dilaporkan pada {n:,} penerbangan, terbanyak {airline} ({m:,} penerbangan).",
    "metrik": "Metrik kualitas: kelengkapan {kel}%, validitas {val}%, konsistensi {kon}%, keunikan {unik}%; skor {skor}%.",
}


def _pct_id(x):
    return f"{x:.1%}".replace(".", ",")


def build(df, F, metrics, scorecard):
    base = ~F["DUP"]
    n = int(base.sum())
    valid = int((F["VALID"] & base).sum())
    warn_only = int(((F["HAS_WARNING"] & ~F["HAS_INVALID"]) & base).sum())
    inv = int((F["HAS_INVALID"] & base).sum())
    dup_rows = int(F["DUP"].sum())

    out = [TEMPLATES["umum"].format(
        valid=valid, n=n, p_valid=_pct_id(valid / n), warn=warn_only, inv=inv)]

    for flag, tpl in [("WARN_MISS_DETAIL", "detail_kosong"),
                      ("WARN_MISS_DIST", "jarak_kosong"),
                      ("WARN_NAT", "nat_salah")]:
        m = F[flag] & base
        k = int(m.sum())
        if k:
            top = df.loc[m, "airlines_id"].value_counts()
            out.append(TEMPLATES[tpl].format(n=k, airline=top.index[0], m=int(top.iloc[0])))

    if dup_rows:
        top = df.loc[F["DUP"], "airlines_id"].value_counts()
        out.append(TEMPLATES["duplikat"].format(
            rows=dup_rows, share=_pct_id(top.iloc[0] / dup_rows), airline=top.index[0]))

    zero_dist = F["INV_DIST_ZERO"] & base
    if zero_dist.any():
        top = df.loc[zero_dist, "airlines_id"].value_counts()
        out.append(TEMPLATES["jarak_nol"].format(
            n=int(zero_dist.sum()), airline=top.index[0], m=int(top.iloc[0])))

    out.append(TEMPLATES["metrik"].format(
        kel=metrics["kelengkapan"], val=metrics["validitas"], kon=metrics["konsistensi"],
        unik=metrics["keunikan"], skor=metrics["skor"]))
    return out
