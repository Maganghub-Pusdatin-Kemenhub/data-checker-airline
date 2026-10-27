"""Check normalized rows in memory; no source loading or persistence."""

from etl_trace import action, span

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


@action("pipeline.rows.build")
def build(frame: pd.DataFrame, progress: Progress | None = None) -> CheckedRows:
    with span("pipeline.rows.build.check_not_frame_index_is_unique"):
        if not frame.index.is_unique:
            raise ValueError("Indeks tabel pemeriksaan harus unik agar rincian tetap sejajar.")
    # evaluate() adds numeric helper columns. Keep the caller's table intact.
    with span("pipeline.rows.build.frame"):
        frame = frame.copy(deep=True)
    with span("pipeline.rows.build.check_progress"):
        if progress:
            progress("Memeriksa aturan spesifikasi", 15)
    with span("pipeline.rows.build.flags_nationalities"):
        flags, nationalities = spec_rules.evaluate(frame)
    with span("pipeline.rows.build.check_progress_4"):
        if progress:
            progress("Pelabelan record", 45)
    with span("pipeline.rows.build.flags"):
        flags = labels.classify(flags)
    with span("pipeline.rows.build.flags_dup"):
        flags["DUP"] = labels.duplicate_mask(frame)
    return CheckedRows(frame, flags, nationalities)
