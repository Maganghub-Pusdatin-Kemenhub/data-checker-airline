def build(df, F, metrics, scorecard):
    base = ~F["DUP"]
    n = int(base.sum())
    valid = int((F["VALID"] & base).sum())
    warn_only = int(((F["HAS_WARNING"] & ~F["HAS_INVALID"]) & base).sum())
    inv = int((F["HAS_INVALID"] & base).sum())
    dup_rows = int(F["DUP"].sum())

    out = [
        f"{valid:,} dari {n:,} record valid ({valid / n:.1%}); {warn_only:,} perlu perbaikan kelengkapan; {inv:,} memuat nilai mustahil."
    ]

    for flag, label in [("WARN_MISS_DETAIL", "rincian kebangsaan"),
                        ("WARN_MISS_DIST", "jarak penerbangan"),
                        ("WARN_NAT", "kode kebangsaan")]:
        m = F[flag] & base
        k = int(m.sum())
        if not k:
            continue
        top = df.loc[m, "airlines_id"].value_counts()
        out.append(f"{label.capitalize()} tidak lengkap pada {k:,} penerbangan, terbanyak {top.index[0]} ({top.iloc[0]:,} penerbangan).")

    if dup_rows:
        top = df.loc[F["DUP"], "airlines_id"].value_counts()
        out.append(f"{dup_rows:,} baris duplikat (penerbangan tercatat lebih dari sekali); {top.iloc[0] / dup_rows:.0%} di antaranya {top.index[0]}.")

    if inv:
        zero_dist = F["INV_DIST_ZERO"] & base
        if zero_dist.any():
            top = df.loc[zero_dist, "airlines_id"].value_counts()
            out.append(f"Jarak 0 km dilaporkan pada {int(zero_dist.sum()):,} penerbangan, terbanyak {top.index[0]} ({top.iloc[0]:,}).")

    out.append(f"Metrik kualitas: kelengkapan {metrics['kelengkapan']}%, validitas {metrics['validitas']}%, "
               f"konsistensi {metrics['konsistensi']}%, keunikan {metrics['keunikan']}%, "
               f"ketepatan waktu {metrics['ketepatan_waktu']}%.")
    return out
