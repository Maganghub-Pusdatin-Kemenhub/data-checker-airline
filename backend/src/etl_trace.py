from collections.abc import Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from types import TracebackType
from typing import Any, IO, TypedDict
from uuid import uuid4


# --- CONTEXT & TIMESTAMP HELPERS ---

class _SpanItem(TypedDict):
    id: str
    children_ns: int


_current: ContextVar["Trace | None"] = ContextVar("etl_trace", default=None)
_stack: ContextVar[tuple[_SpanItem, ...]] = ContextVar("etl_spans", default=())


# Function to return current UTC timestamp in ISO-8601 format, because spans record wall-clock boundaries
def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


# --- TRACE & SPAN WRITER ---

class Trace:

    # Function to initialize trace metadata and output directory, because JSONL logs are opened on enter
    def __init__(self, directory: str | Path, month: object, trace_id: str | None = None, process: str = "worker") -> None:
        self.trace_id = trace_id or str(uuid4())
        self.month = str(month)[:7]
        self.process = process
        self.run_id: str | None = None
        self.exit_code: int = 0
        self.directory = Path(directory)
        self.events = 0
        self.logging_ns = 0
        self.path: Path
        self.file: IO[str]
        self.token: Token[Trace | None]
        self.started: int = 0
        self.started_utc: str = ""

    # Function to open a unique trace JSONL file and activate contextvar state, because traces never overwrite
    def __enter__(self) -> "Trace":
        self.directory.mkdir(parents=True, exist_ok=True)
        suffix = "" if self.process == "worker" else "-" + self.process
        self.path = self.directory / f"{self.trace_id}{suffix}.jsonl"
        self.file = self.path.open("x", encoding="utf-8", buffering=1)  # line-buffered exclusive create
        self.token = _current.set(self)
        self.started = time.perf_counter_ns()
        self.started_utc = utc()
        return self

    # Function to append one JSONL event while tracking logging overhead, because self_ms excludes trace I/O
    def emit(self, event: dict[str, Any]) -> None:
        before = time.perf_counter_ns()
        event.update(trace_id=self.trace_id, run_id=self.run_id, month=self.month, process=self.process)
        self.file.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
        self.events += 1
        self.logging_ns += time.perf_counter_ns() - before

    # Function to write the summary trace.complete event and close the handle, because exits must reset contextvars
    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        try:
            self.emit(dict(
                operation="trace.complete", span_id=str(uuid4()), parent_span_id=None,
                started_at_utc=self.started_utc, finished_at_utc=utc(),
                duration_ms=(time.perf_counter_ns() - self.started) / 1e6,
                status="error" if kind or getattr(self, "exit_code", 0) else "ok",
                error=kind.__name__ if kind else None,
                events=self.events, logging_ms=self.logging_ns / 1e6,
                boundary="through connection cleanup; excludes final event write and log close",
            ))
        finally:
            _current.reset(self.token)
            self.file.close()


# Function to retrieve the active Trace context if any, because instrumentation is a no-op in un-traced runs
def current() -> Trace | None:
    return _current.get()


# Function to time an operation span and track exclusive self_ms, because nested spans subtract child time
@contextmanager
def span(operation: str, **counts: Any) -> Generator[dict[str, Any], None, None]:
    trace = current()
    if trace is None:
        yield counts
        return
    stack = _stack.get()
    item: _SpanItem = {"id": str(uuid4()), "children_ns": 0}
    token = _stack.set((*stack, item))
    started, wall, error = time.perf_counter_ns(), utc(), None
    try:
        yield counts
    except BaseException as exc:
        error = type(exc).__name__
        raise
    finally:
        duration = time.perf_counter_ns() - started
        _stack.reset(token)
        if stack:
            stack[-1]["children_ns"] += duration  # deduct child duration from parent self_ms
        trace.emit(dict(
            operation=operation, span_id=item["id"],
            parent_span_id=stack[-1]["id"] if stack else None,
            started_at_utc=wall, finished_at_utc=utc(), duration_ms=duration / 1e6,
            self_ms=max(0, duration - item["children_ns"]) / 1e6,
            status="error" if error else "ok", error=error, **counts,
        ))


# --- TIMED MYSQL PROXIES ---

class TimedCursor:
    # Omit SQL parameter values from spans so payloads and secrets stay out of trace logs.

    # Function to wrap a raw DB cursor with span timing, because SQL timings must exclude secrets and params
    def __init__(self, cursor: Any, conn: "TimedConnection") -> None:
        self.cursor = cursor
        self.connection = conn

    # Function to delegate uninstrumented cursor attributes to the underlying driver cursor
    def __getattr__(self, name: str) -> Any:
        return getattr(self.cursor, name)

    # Function to enter the underlying cursor context manager
    def __enter__(self) -> "TimedCursor":
        self.cursor.__enter__()
        return self

    # Function to time cursor exit and close, because driver cleanup can flush buffered results
    def __exit__(self, *args: Any) -> Any:
        with span("sql.cursor.close"):
            return self.cursor.__exit__(*args)

    # Function to execute one parameterized query under a hashed statement span, because raw params stay hidden
    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        kind = sql.strip().split()[0].lower()
        with span("sql." + kind, statement_id=hashlib.sha256(sql.encode()).hexdigest()[:12]):
            return self.cursor.execute(sql, params)

    # Function to execute a batch insert under a counted batch span, because publish splits large tables
    def executemany(self, sql: str, params: Sequence[Any]) -> Any:
        table = sql.split()[2] if sql.upper().startswith("INSERT INTO ") else "batch"
        self.connection.batches += 1
        with span("sql.insert." + table, count=len(params), batch_no=self.connection.batches):
            return self.cursor.executemany(sql, params)

    # Function to fetch all cursor rows and log row count, because bulk reads dominate DB latency
    def fetchall(self) -> list[Any]:
        with span("sql.fetchall") as info:
            result: list[Any] = self.cursor.fetchall()
            info["count"] = len(result)
            return result

    # Function to fetch one cursor row under a trace span
    def fetchone(self) -> Any:
        with span("sql.fetchone"):
            return self.cursor.fetchone()


class TimedConnection:

    # Function to wrap a MySQL connection with batch counters and trace spans, because commits need clear latency tracking
    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self.batches = 0

    # Function to delegate uninstrumented connection methods to the driver connection
    def __getattr__(self, name: str) -> Any:
        return getattr(self.conn, name)

    # Function to open a TimedCursor around driver cursor creation
    def cursor(self, *args: Any, **kwargs: Any) -> TimedCursor:
        with span("sql.cursor.open"):
            return TimedCursor(self.conn.cursor(*args, **kwargs), self)

    # Function to commit the DB transaction under a timed span
    def commit(self) -> Any:
        with span("sql.commit", outcome_on_disconnect="unknown; inspect run_id before retry"):
            return self.conn.commit()

    # Function to rollback the DB transaction under a timed span
    def rollback(self) -> Any:
        with span("sql.rollback"):
            return self.conn.rollback()

    # Function to close the DB connection under a timed span
    def close(self) -> Any:
        with span("sql.connection.close"):
            return self.conn.close()
