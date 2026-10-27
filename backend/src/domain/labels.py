from etl_trace import action

from domain.spec_rules import FORMAT_FLAGS, MISS_FLAGS, WARN_FLAGS

KEY = ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST"]


@action("domain.labels.classify")
def classify(F):
    """Hitung dua penanda per rekaman.

    LENGKAP: semua field wajib terisi (kelengkapan saja, tanpa klaim mutu).
    ISI: verdikt yang sudah TERBACA selalu ditampilkan, lengkap atau tidak
    (flag FORMAT_*/WARN_* hanya bisa menyala saat inputnya ada). "Tidak
    Dinilai" hanya untuk baris tidak lengkap yang tidak punya pelanggaran
    terbaca. "Valid" tetap menuntut LENGKAP supaya menghapus field tidak
    bisa membuat rekaman tampak valid. Bila Tidak Sesuai dan Warning
    dua-duanya kena, aturan tertulis yang menang.
    """
    F = F.copy()
    F["LENGKAP"] = ~F[MISS_FLAGS].any(axis=1)
    tidak_sesuai = F[FORMAT_FLAGS].any(axis=1)
    tidak_wajar = F[WARN_FLAGS].any(axis=1)
    F["ISI"] = "Tidak Dinilai"
    F.loc[tidak_wajar, "ISI"] = "Warning"
    F.loc[tidak_sesuai, "ISI"] = "Tidak Sesuai"
    F.loc[F["LENGKAP"] & ~tidak_wajar & ~tidak_sesuai, "ISI"] = "Valid"
    return F


@action("domain.labels.duplicate_mask")
def duplicate_mask(df):
    return df.groupby(KEY)["id"].transform("size") > 1
