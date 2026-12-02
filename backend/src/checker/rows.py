from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from checker import labels, spec_rules

# --- TYPES ---

Progress = Callable[[str, int], None]


@dataclass
class CheckedRows:
    frame: pd.DataFrame
    flags: pd.DataFrame
    nationalities: pd.DataFrame


# --- ROW CHECKING ---

# Function to run all row-level checks on normalized flights, because reports need aligned flags and nationalities
def build(flights: pd.DataFrame, progress: Progress | None = None) -> CheckedRows:
    if not flights.index.is_unique:
        raise ValueError("Indeks tabel pemeriksaan harus unik agar rincian tetap sejajar.")

    # Copy before evaluate() adds *_N columns so we never mutate the caller's DataFrame
    flights = flights.copy(deep=True)

    # This part strips trailing spaces from airline codes, because whitespace variants share one airline identity
    if "airlines_id" in flights.columns:
        raw_airlines = flights["airlines_id"]
        if any(isinstance(code, str) and code.endswith(" ") for code in raw_airlines):
            cleaned = [code.rstrip(" ") if isinstance(code, str) else code for code in raw_airlines]
            flights["airlines_id"] = pd.Series(cleaned, index=flights.index)

    # This part runs rules, labels, and duplicate detection in sequence
    if progress:
        progress("Memeriksa aturan spesifikasi", 15)
    flags, nationalities = spec_rules.evaluate(flights)
    if progress:
        progress("Pelabelan record", 45)
    flags = labels.classify(flags)
    flags["DUP"] = labels.duplicate_mask(flights)
    flags["IS_FINDING"] = labels.finding_mask(flags)
    return CheckedRows(flights, flags, nationalities)
