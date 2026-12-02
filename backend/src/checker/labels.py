import pandas as pd

from checker.spec_rules import FORMAT_FLAGS, MISS_FLAGS, WARN_FLAGS

# --- CONSTANTS ---

KEY = ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST"]


# --- CLASSIFICATION ---

# Function to assign LENGKAP and ISI labels per row, because completeness and content are separate dimensions
def classify(flags: pd.DataFrame) -> pd.DataFrame:
    out = flags.copy()
    out["LENGKAP"] = ~out[MISS_FLAGS].any(axis=1)
    non_conforming = out[FORMAT_FLAGS].any(axis=1)
    unreasonable = out[WARN_FLAGS].any(axis=1)

    # This part applies ISI precedence, because format errors outrank warnings and Valid requires completeness
    out["ISI"] = "Tidak Dinilai"
    out.loc[unreasonable, "ISI"] = "Warning"
    out.loc[non_conforming, "ISI"] = "Tidak Sesuai"
    out.loc[out["LENGKAP"] & ~unreasonable & ~non_conforming, "ISI"] = "Valid"
    return out


# Function to mark duplicate flight keys, because duplicates are tracked separately from LENGKAP and ISI
def duplicate_mask(flights: pd.DataFrame) -> pd.Series:
    return flights.groupby(KEY)["id"].transform("size") > 1


# Function to mark rows with any data-quality issue, because findings and DB storage share one definition
def finding_mask(flags: pd.DataFrame) -> pd.Series:
    return (~flags["LENGKAP"]) | flags["ISI"].ne("Valid") | flags["DUP"]
