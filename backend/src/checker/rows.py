from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from checker import labels, spec_rules
from etl_trace import span

# --- TYPES ---

Progress = Callable[[str, int], None]


# Function to create an empty airline-code map, because strict typing cannot infer bare dict types
def _empty_codes() -> dict[Hashable, str]:
    return {}


@dataclass
class CheckedRows:
    frame: pd.DataFrame
    flags: pd.DataFrame
    nationalities: pd.DataFrame
    submitted_airline_codes: dict[Hashable, str] = field(default_factory=_empty_codes)


# --- ROW CHECKING ---

# Function to run all row-level checks on normalized flights, because reports need aligned flags and nationalities
def build(
    flights: pd.DataFrame,
    progress: Progress | None = None,
    *,
    preserve_airline_codes: bool = False,
) -> CheckedRows:
    with span("checker.rows.build"):         # measure total row-checking duration
        if not flights.index.is_unique:
            raise ValueError("Indeks tabel pemeriksaan harus unik agar rincian tetap sejajar.")

        # Copy before evaluate() adds *_N columns so we never mutate the caller's DataFrame
        flights = flights.copy(deep=True)

        # This part strips trailing spaces from airline codes while saving originals for source payload fidelity
        if preserve_airline_codes:
            submitted_codes: dict[Hashable, str] = {}
        else:
            raw_airlines: Any = flights.get("airlines_id", {})
            submitted_codes = {
                idx: code
                for idx, code in raw_airlines.items()
                if isinstance(code, str) and code.endswith(" ")
            }
            if submitted_codes:
                cleaned = [code.rstrip(" ") if isinstance(code, str) else code for code in flights["airlines_id"]]
                flights["airlines_id"] = pd.Series(cleaned, index=flights.index)

        # This part runs rules, labels, and duplicate detection in sequence
        if progress:
            progress("Memeriksa aturan spesifikasi", 15)
        flags, nationalities = spec_rules.evaluate(flights)
        if progress:
            progress("Pelabelan record", 45)
        flags = labels.classify(flags)
        flags["DUP"] = labels.duplicate_mask(flights)
        return CheckedRows(flights, flags, nationalities, submitted_codes)
