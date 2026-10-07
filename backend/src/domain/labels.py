import numpy as np

WARN_FLAGS = ["WARN_MISS_DIST", "WARN_MISS_PCF", "WARN_HOUR_NULL", "WARN_HOUR_MALF",
              "WARN_MISS_DETAIL", "WARN_NAT", "WARN_PAXNAT"]
KEY = ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST"]


def classify(F):
    F = F.copy()
    F["HAS_INVALID"] = F["INV_PCF_ZERO"] | F["INV_DIST_ZERO"]
    F["HAS_WARNING"] = F[WARN_FLAGS].any(axis=1)
    F["VALID"] = ~F["HAS_INVALID"] & ~F["HAS_WARNING"]
    return F


def duplicate_mask(df):
    return df.groupby(KEY)["id"].transform("size") > 1


def record_classes(F):
    return np.select(
        [F["DUP"], F["HAS_INVALID"] & F["HAS_WARNING"], F["HAS_INVALID"], F["HAS_WARNING"]],
        ["Duplicate", "Invalid+Warning", "Invalid", "Warning"],
        default="Valid",
    )
