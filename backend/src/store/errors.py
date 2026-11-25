from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

# --- DOMAIN ERRORS ---


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    INGESTED = "ingested"
    PUBLISHED = "published"
    SUPERSEDED = "superseded"
    FAILED = "failed"
    METADATA_ONLY = "metadata_only"


@dataclass(frozen=True)
class RunOutcome:
    run_id: str
    status: RunStatus
    month: str | None = None
    source: str | None = None
    record_count: int | None = None


class DatabaseConfigurationError(ValueError):
    pass


class WorkerBusy(RuntimeError):
    pass


class RunIdConflict(RuntimeError):
    pass


class RunAlreadyExists(RuntimeError):

    # Function to store the conflicting run metadata and typed outcome, because callers inspect existing status cleanly
    def __init__(self, run: dict[str, Any], *, prefix: str = "Run") -> None:
        self.run = run
        self.outcome = RunOutcome(
            run_id=str(UUID(str(run["run_id"]))),
            status=RunStatus(str(run["status"])),
            month=run.get("month"),
            source=run.get("source"),
            record_count=run.get("record_count"),
        )
        super().__init__(f"{prefix} {run['run_id']} already exists with status {run['status']}.")


class SourceIntegrityError(RuntimeError):
    pass
