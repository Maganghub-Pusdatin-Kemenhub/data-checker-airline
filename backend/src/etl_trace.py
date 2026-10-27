"""Complete opt-in ETL action tracing; never a dashboard data source.

Loops over in-memory rows are one action with counts; SQL batches are individual
spans. Nested durations overlap: use self_ms, never sum inclusive durations.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps
import json
import hashlib
from pathlib import Path
import time
from uuid import uuid4

_current = ContextVar('etl_trace', default=None)
_stack = ContextVar('etl_spans', default=())


def utc():
    return datetime.now(timezone.utc).isoformat()


class Trace:
    def __init__(self, directory, month, trace_id=None, process='worker'):
        self.trace_id = trace_id or str(uuid4())
        self.month, self.process, self.run_id = str(month)[:7], process, None
        self.directory = Path(directory)
        self.events = self.logging_ns = 0

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        suffix = '' if self.process == 'worker' else '-' + self.process
        self.path = self.directory / f'{self.trace_id}{suffix}.jsonl'
        self.file = self.path.open('x', encoding='utf-8', buffering=1)
        self.token = _current.set(self)
        self.started = time.perf_counter_ns()
        self.started_utc = utc()
        return self

    def emit(self, event):
        before = time.perf_counter_ns()
        event.update(trace_id=self.trace_id, run_id=self.run_id, month=self.month, process=self.process)
        self.file.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + '\n')
        self.events += 1
        self.logging_ns += time.perf_counter_ns() - before

    def __exit__(self, kind, exc, tb):
        try:
            self.emit(dict(operation='trace.complete', span_id=str(uuid4()), parent_span_id=None,
                           started_at_utc=self.started_utc, finished_at_utc=utc(),
                           duration_ms=(time.perf_counter_ns()-self.started)/1e6,
                           status='error' if kind or getattr(self, 'exit_code', 0) else 'ok', error=kind.__name__ if kind else None,
                           events=self.events, logging_ms=self.logging_ns/1e6,
                           boundary='through connection cleanup; excludes final event write and log close'))
        finally:
            _current.reset(self.token)
            self.file.close()


def current():
    return _current.get()


@contextmanager
def span(operation, **counts):
    trace = current()
    if trace is None:
        yield counts
        return
    stack = _stack.get()
    item = {'id': str(uuid4()), 'children_ns': 0}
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
            stack[-1]['children_ns'] += duration
        trace.emit(dict(operation=operation, span_id=item['id'],
                        parent_span_id=stack[-1]['id'] if stack else None,
                        started_at_utc=wall, finished_at_utc=utc(), duration_ms=duration/1e6,
                        self_ms=max(0, duration-item['children_ns'])/1e6,
                        status='error' if error else 'ok', error=error, **counts))


def action(operation):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            with span(operation):
                return fn(*args, **kwargs)
        return wrapped
    return decorate


class TimedCursor:
    def __init__(self, cursor, connection):
        self.cursor = cursor
        self.connection = connection

    def __getattr__(self, name):
        return getattr(self.cursor, name)

    def __enter__(self):
        self.cursor.__enter__()
        return self

    def __exit__(self, *args):
        with span('sql.cursor.close'):
            return self.cursor.__exit__(*args)

    def execute(self, sql, params=()):
        # Only statement kind and table names, never values or parameter strings.
        kind = sql.strip().split()[0].lower()
        with span('sql.' + kind, statement_id=hashlib.sha256(sql.encode()).hexdigest()[:12]):
            return self.cursor.execute(sql, params)

    def executemany(self, sql, params):
        table = sql.split()[2] if sql.upper().startswith('INSERT INTO ') else 'batch'
        self.connection.batches += 1
        with span('sql.insert.' + table, count=len(params), batch_no=self.connection.batches):
            return self.cursor.executemany(sql, params)

    def fetchall(self):
        with span('sql.fetchall') as info:
            result = self.cursor.fetchall()
            info['count'] = len(result)
            return result

    def fetchone(self):
        with span('sql.fetchone'):
            return self.cursor.fetchone()


class TimedConnection:
    def __init__(self, conn):
        self.conn = conn
        self.batches = 0

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def cursor(self, *args, **kwargs):
        with span('sql.cursor.open'):
            return TimedCursor(self.conn.cursor(*args, **kwargs), self)

    def commit(self):
        with span('sql.commit', outcome_on_disconnect='unknown; inspect run_id before retry'):
            return self.conn.commit()

    def rollback(self):
        with span('sql.rollback'):
            return self.conn.rollback()

    def close(self):
        with span('sql.connection.close'):
            return self.conn.close()
