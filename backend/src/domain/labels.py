from domain.spec_rules import FORMAT_FLAGS, MISS_FLAGS, WARN_FLAGS

KEY = ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST"]


def classify(F):
    """Hitung dua penanda per rekaman.

    LENGKAP: semua field wajib terisi (kelengkapan saja, tanpa klaim mutu).
    ISI: "Valid" menuntut LENGKAP sekaligus bebas pelanggaran tertulis dan
    bebas masalah kewajaran; baris tidak lengkap TIDAK BISA berlabel Valid
    karena pemeriksaan isinya belum bisa disimpulkan. Baris tidak lengkap
    mendapat "Tidak Dinilai". Bila Tidak Sesuai dan Warning dua-duanya kena,
    aturan tertulis yang menang.
    """
    F = F.copy()
    F["LENGKAP"] = ~F[MISS_FLAGS].any(axis=1)
    tidak_sesuai = F[FORMAT_FLAGS].any(axis=1)
    tidak_wajar = F[WARN_FLAGS].any(axis=1)
    F["ISI"] = "Tidak Dinilai"
    F.loc[F["LENGKAP"], "ISI"] = "Valid"
    F.loc[F["LENGKAP"] & tidak_wajar, "ISI"] = "Warning"
    F.loc[F["LENGKAP"] & tidak_sesuai, "ISI"] = "Tidak Sesuai"
    return F


def duplicate_mask(df):
    return df.groupby(KEY)["id"].transform("size") > 1
