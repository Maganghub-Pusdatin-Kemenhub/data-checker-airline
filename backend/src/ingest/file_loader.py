from collections.abc import Iterable
import json
from pathlib import Path
from typing import Any, cast

import pandas as pd

from etl_trace import span

# --- SCHEMA CONTRACT ---

FIELD_ALIASES = {
    "PASSANGER": "PASSENGER",
    "PASSANGER_SEAT": "PASSENGER_SEAT",
    "details": "PASSENGER_DETAIL",
}

NUM_COLS = ["DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]

REQUIRED_COLS = [
    "id", "airlines_id", "FLT_NUMBER", "FLT_DATE", "ORI", "DEST",
    "DISTANCE", "AIRCRAFT_HOUR", "PCF", "PASSENGER_SEAT", "PASSENGER",
    "PASSENGER_DETAIL",
]
OPTIONAL_COLS = ["ref_id", "IS_INTERNATIONAL"]
CONTRACT_COLS = [
    "id", "ref_id", "airlines_id", "FLT_NUMBER", "FLT_DATE", "ORI", "DEST",
    "DISTANCE", "AIRCRAFT_HOUR", "PCF", "IS_INTERNATIONAL", "PASSENGER_SEAT",
    "PASSENGER", "PASSENGER_DETAIL",
]


class SourceError(Exception):
    pass


class EmptySourceError(SourceError):
    pass


# --- HELPERS ---

# Function to create an empty contract-shaped DataFrame, because empty exports still return valid column dtypes
def _empty_frame() -> pd.DataFrame:
    flights = pd.DataFrame({col: pd.Series(dtype="object") for col in CONTRACT_COLS})
    flights["FLT_DATE"] = pd.Series(dtype="datetime64[ns]")
    for col in NUM_COLS:
        flights[col + "_N"] = pd.Series(dtype="float64")
    return flights[CONTRACT_COLS + [col + "_N" for col in NUM_COLS]]


# --- NORMALIZATION & LOADING ---

# Function to normalize raw source records into a typed flight DataFrame, because checks assume fixed column names
def normalize(records: object) -> pd.DataFrame:
    with span("ingest.file_loader.normalize"):
        if records is None:
            return _empty_frame()
        if not isinstance(records, (list, tuple)):
            raise SourceError(f"Sumber harus berupa daftar record, bukan {type(records).__name__}.")
        rows: list[Any] = list(cast(Iterable[Any], records))
        if not rows:
            return _empty_frame()
        if not all(isinstance(row, dict) for row in rows):
            raise SourceError("Setiap record sumber harus berupa objek.")

        # Rename misspelled source keys once at the input boundary so downstream code stays uniform
        flights = pd.DataFrame(rows).rename(columns=FIELD_ALIASES)
        duplicates = flights.columns[flights.columns.duplicated()].tolist()
        if duplicates:
            raise SourceError("Sumber memuat kolom ganda setelah pemetaan ejaan: " + ", ".join(duplicates))

        missing = [col for col in REQUIRED_COLS if col not in flights.columns]
        if missing:
            raise SourceError("Kolom wajib tidak ada pada sumber: " + ", ".join(missing))

        for col in OPTIONAL_COLS:
            if col not in flights.columns:
                flights[col] = None

        # This part parses dates and numeric columns safely so invalid values become NaT/NaN instead of crashing
        flights = flights[CONTRACT_COLS].reset_index(drop=True)
        flights["FLT_DATE"] = pd.to_datetime(flights["FLT_DATE"], errors="coerce", format="mixed")  # parse each cell independently
        for col in NUM_COLS:
            with span("normalize.numeric." + col, count=len(flights)):
                flights[col + "_N"] = pd.to_numeric(flights[col], errors="coerce")
        return flights[CONTRACT_COLS + [col + "_N" for col in NUM_COLS]]


# Function to verify a normalized DataFrame has usable flights, because empty/dateless exports must fail closed
def check_ready(flights: pd.DataFrame, origin: str = "source") -> pd.DataFrame:
    with span("ingest.file_loader.check_ready"):
        if flights.empty:
            raise EmptySourceError(f"{origin} tidak berisi record.")
        if not flights["FLT_DATE"].notna().any():
            raise EmptySourceError(f"{origin} tidak memuat satu pun FLT_DATE yang dapat diurai.")
        return flights


# Function to read and validate a local JSON export file, because tests and CLI support file inputs
def load(path: str | Path) -> pd.DataFrame:
    with span("ingest.file_loader.load"):
        with open(path, encoding="utf-8") as stream:  # read full monthly JSON array from disk
            records = json.load(stream)
        return check_ready(normalize(records), origin=f"Berkas sumber {path}")
