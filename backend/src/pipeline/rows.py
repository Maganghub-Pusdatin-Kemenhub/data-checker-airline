"""Check normalized rows in memory; no source loading or persistence."""

from dataclasses import dataclass
from typing import Callable

import pandas as pd

from domain import labels, spec_rules

Progress = Callable[[str, int], None]


@dataclass
class CheckedRows:
    frame: pd.DataFrame
    flags: pd.DataFrame
    nationalities: pd.DataFrame


def build(frame: pd.DataFrame, progress: Progress | None = None) -> CheckedRows:
    if not frame.index.is_unique:
        raise ValueError("Indeks tabel pemeriksaan harus unik agar rincian tetap sejajar.")
    # evaluate() adds numeric helper columns. Keep the caller's table intact.
    frame = frame.copy(deep=True)
    if progress:
        progress("Memeriksa aturan spesifikasi", 15)
    flags, nationalities = spec_rules.evaluate(frame)
    if progress:
        progress("Pelabelan record", 45)
    flags = labels.classify(flags)
    flags["DUP"] = labels.duplicate_mask(frame)
    return CheckedRows(frame, flags, nationalities)
