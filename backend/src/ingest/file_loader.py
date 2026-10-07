import json

import pandas as pd

RENAME = {
    "PASSANGER": "PASSENGER",
    "PASSANGER_SEAT": "PASSENGER_SEAT",
    "details": "PASSENGER_DETAIL",
}
NUM_COLS = ["DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]


def load(path):
    raw = json.load(open(path, encoding="utf-8"))
    df = pd.DataFrame(raw).rename(columns=RENAME)
    df["FLT_DATE"] = pd.to_datetime(df["FLT_DATE"], errors="coerce")
    for c in NUM_COLS:
        df[c + "_N"] = pd.to_numeric(df[c], errors="coerce")
    return df
