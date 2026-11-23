"""Check normalized rows in memory; no source loading or persistence."""

from etl_trace import action, span

from dataclasses import dataclass, field
from typing import Callable, Hashable

import pandas as pd

from domain import labels, spec_rules

Progress = Callable[[str, int], None]


@dataclass
class CheckedRows:
    frame: pd.DataFrame
    flags: pd.DataFrame
    nationalities: pd.DataFrame
    submitted_airline_codes: dict[Hashable, str] = field(default_factory=dict)


@action("pipeline.rows.build")
def build(frame: pd.DataFrame, progress: Progress | None = None, *, preserve_airline_codes: bool = False) -> CheckedRows:
    with span("pipeline.rows.build.check_not_frame_index_is_unique"):
        if not frame.index.is_unique:
            raise ValueError("Indeks tabel pemeriksaan harus unik agar rincian tetap sejajar.")
    # evaluate() adds numeric helper columns. Keep the caller's table intact.
    with span("pipeline.rows.build.frame"):
        frame = frame.copy(deep=True)
        if preserve_airline_codes:
            submitted_airline_codes = {}
        else:
            submitted_airline_codes = {
                index: code for index, code in frame.get("airlines_id", {}).items()
                if isinstance(code, str) and code.endswith(" ")
            }
            if submitted_airline_codes:
                frame["airlines_id"] = frame["airlines_id"].map(
                    lambda code: code.rstrip(" ") if isinstance(code, str) else code
                )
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
    return CheckedRows(frame, flags, nationalities, submitted_airline_codes)
