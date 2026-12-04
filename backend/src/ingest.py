from collections.abc import Iterable
from typing import Any, cast

import httpx
import pandas as pd

import config

# --- SCHEMA CONTRACT ---

FIELD_ALIASES = {"PASSANGER": "PASSENGER", "PASSANGER_SEAT": "PASSENGER_SEAT", "details": "PASSENGER_DETAIL"}
NUM_COLS = ["DISTANCE", "PCF", "PASSENGER_SEAT", "PASSENGER", "IS_INTERNATIONAL"]
REQUIRED_COLS = [
    "id", "airlines_id", "FLT_NUMBER", "FLT_DATE", "ORI", "DEST",
    "DISTANCE", "AIRCRAFT_HOUR", "PCF", "PASSENGER_SEAT", "PASSENGER", "PASSENGER_DETAIL",
]
OPTIONAL_COLS = ["ref_id", "IS_INTERNATIONAL"]
CONTRACT_COLS = [
    "id", "ref_id", "airlines_id", "FLT_NUMBER", "FLT_DATE", "ORI", "DEST",
    "DISTANCE", "AIRCRAFT_HOUR", "PCF", "IS_INTERNATIONAL", "PASSENGER_SEAT", "PASSENGER", "PASSENGER_DETAIL",
]


# --- HUBNET FETCH ---

# Function to fetch one complete month of flight records from HUBNET, because partial months must never publish
def fetch_month(month: str) -> list[dict[str, Any]]:
    if not config.HUBNET_USER or not config.HUBNET_PASS:
        raise RuntimeError("Kredensial HUBNET belum diisi di backend/.env (HUBNET_USER, HUBNET_PASS).")

    with (
        httpx.Client(
            base_url=config.HUBNET_BASE_URL,
            auth=(config.HUBNET_USER, config.HUBNET_PASS),
            timeout=60,
        ) as client,
        client.stream("POST", "/nle-udara/get-data-pax-airlines", data={"month": month}) as response,
    ):
        response.raise_for_status()
        response.read()
        raw: Any = response.json()

    if not isinstance(raw, list) or not raw:
        raise RuntimeError("Berkas bulanan harus berupa array objek yang tidak kosong.")
    raw_list = cast(list[Any], raw)
    records: list[dict[str, Any]] = [cast(dict[str, Any], r) for r in raw_list if isinstance(r, dict)]
    if len(records) != len(raw_list):
        raise RuntimeError("Berkas bulanan harus berupa array objek yang tidak kosong.")
    return records


# --- NORMALIZATION ---

# Function to normalize raw source records into a typed flight DataFrame, because checks assume fixed column names
def normalize(records: object) -> pd.DataFrame:
    if records is None or (isinstance(records, (list, tuple)) and not records):
        empty = pd.DataFrame({col: pd.Series(dtype="object") for col in CONTRACT_COLS})
        empty["FLT_DATE"] = pd.Series(dtype="datetime64[ns]")
        for col in NUM_COLS:
            empty[col + "_N"] = pd.Series(dtype="float64")
        return empty[CONTRACT_COLS + [col + "_N" for col in NUM_COLS]]

    if not isinstance(records, (list, tuple)):
        raise ValueError(f"Sumber harus berupa daftar record, bukan {type(records).__name__}.")

    rows: list[Any] = list(cast(Iterable[Any], records))
    if not all(isinstance(row, dict) for row in rows):
        raise ValueError("Setiap record sumber harus berupa objek.")

    # Rename misspelled source keys once at the input boundary so downstream code stays uniform.
    flights = pd.DataFrame(rows).rename(columns=FIELD_ALIASES)
    duplicates = flights.columns[flights.columns.duplicated()].tolist()
    if duplicates:
        raise ValueError("Sumber memuat kolom ganda setelah pemetaan ejaan: " + ", ".join(duplicates))

    missing = [col for col in REQUIRED_COLS if col not in flights.columns]
    if missing:
        raise ValueError("Kolom wajib tidak ada pada sumber: " + ", ".join(missing))

    for col in OPTIONAL_COLS:
        if col not in flights.columns:
            flights[col] = None

    flights = flights[CONTRACT_COLS].reset_index(drop=True)
    flights["FLT_DATE"] = pd.to_datetime(flights["FLT_DATE"], errors="coerce", format="mixed")
    for col in NUM_COLS:
        flights[col + "_N"] = pd.to_numeric(flights[col], errors="coerce")
    return flights[CONTRACT_COLS + [col + "_N" for col in NUM_COLS]]


# Function to verify a normalized DataFrame has usable flights, because empty/dateless exports must fail closed
def check_ready(flights: pd.DataFrame, origin: str = "source") -> pd.DataFrame:
    if flights.empty:
        raise ValueError(f"{origin} tidak berisi record.")
    if not flights["FLT_DATE"].notna().any():
        raise ValueError(f"{origin} tidak memuat satu pun FLT_DATE yang dapat diurai.")
    return flights
