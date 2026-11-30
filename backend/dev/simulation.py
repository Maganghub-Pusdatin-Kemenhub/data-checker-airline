import argparse
import json
import os
import re
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import config
import trigger_etl
from store import connection
from worker import parse_month

# --- PATHS & PERSISTENCE HELPERS ---

DIRECTORY = config.RESULTS_DIR / 'simulation'
CONFIG = DIRECTORY / 'config.json'
STATE = DIRECTORY / 'state.json'


# Function to atomically write a JSON state file via temp replace, because crashes cannot truncate simulation state
def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + str(uuid4()) + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    os.replace(temporary, path)


# Function to read a JSON config or state file with an optional fallback
def load(path, default=None):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


# Function to take a non-blocking Windows file lock per tick, because overlapping Task Scheduler ticks must skip cleanly
@contextmanager
def tick_lock():
    import msvcrt
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (DIRECTORY / 'tick.lock').open('a+b') as f:
        if f.tell() == 0:
            f.write(b'0')
            f.flush()                             # seed 1 lock byte for msvcrt byte-range locking
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


# --- SCHEDULER & TICK ENGINE ---

# Function to discover month source files and write scheduler configuration, because tick mode reads fixed sources
def configure(mode, custom=None):
    data_dir = config.DATA_FILE.parent
    config.ensure_standard_export_name(data_dir)
    mappings = {}
    for path in sorted(data_dir.glob('hubnet_*.json')):
        match = re.fullmatch(r'hubnet_(\d{4}-\d{2})\.json', path.name)
        if match and path.is_file():
            mappings[match.group(1)] = path   # map each discovered YYYY-MM export file

    old = load(CONFIG, {})
    for month_key, raw_path in old.get('sources', {}).items():
        candidate = Path(raw_path)
        if month_key not in mappings and candidate.is_file():
            mappings[month_key] = candidate   # preserve previously registered valid sources

    if not mappings:
        raise ValueError('Sumber simulasi belum tersedia di: ' + str(data_dir))
    if mode == 'custom' and custom not in mappings:
        raise ValueError('Bulan pilihan belum memiliki pemetaan sumber.')
    for path in mappings.values():
        if not path.is_file():
            raise ValueError('Sumber simulasi belum tersedia: ' + str(path))
    value = {'revision': str(uuid4()), 'mode': mode, 'month': custom,
             'sources': {k: str(v.resolve()) for k, v in sorted(mappings.items())},
             'simulation': True}
    save(CONFIG, value)
    return value


# Function to choose the next month based on rotate/latest/custom mode, because ticks cycle deterministically
def pick(settings, state):
    months = sorted(settings['sources'])
    if not months:
        raise ValueError('Daftar bulan sumber kosong.')
    if settings['mode'] == 'custom':
        month = settings['month']
        if month not in months:
            raise ValueError('Bulan pilihan tidak dipetakan.')
        return month
    if settings['mode'] == 'latest':
        return months[-1]
    return months[state.get('index', 0) % len(months)]


# Function to query ETL run status using split-aware stage filtering, because split ticks stop at durable intake
def status(run_id, month):
    headers = {'Authorization': 'Bearer ' + config.ETL_CONTROL_TOKEN}
    with httpx.Client(base_url=config.ETL_BASE_URL, timeout=config.ETL_REQUEST_TIMEOUT_SECONDS) as client:
        options = {"stage": "ingest"} if connection.split_enabled() else {}
        value, problem = trigger_etl._request_status(client, run_id, month, headers,
                                                   config.ETL_REQUEST_TIMEOUT_SECONDS, **options)
    return value, problem


# Function to append one structured JSONL tick event for simulation diagnostics
def log(event):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    event['time'] = datetime.now(timezone.utc).isoformat()
    with (DIRECTORY / 'ticks.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps(event) + '\n')


# Function to reconcile pending run_id status and advance or trigger one scheduler tick, because retries preserve UUID
def tick():
    settings = load(CONFIG)
    if not settings:
        raise ValueError('Pasang konfigurasi simulasi terlebih dahulu.')
    state = load(STATE, {'index': 0})
    pending = state.get('pending')
    if pending is None:
        if state.get('revision') != settings['revision']:
            state.update(index=0, revision=settings['revision'])
        month = pick(settings, state)
        pending = {'run_id': str(uuid4()), 'month': month, 'mode': settings['mode'],
                   'revision': settings['revision'], 'index': state['index']}
        state['pending'] = pending
        save(STATE, state)
    event = {**pending, 'event': 'tick',
             'started_at_utc': datetime.now(timezone.utc).isoformat(), 'runner_exit_code': 1}
    import time
    start = time.monotonic()
    try:
        # Poll the persisted run_id first, triggering execution only if missing or still running.
        existing, problem = status(pending['run_id'], pending['month'])
        if existing is None and problem not in ('missing',):
            event.update(status='unconfirmed', problem=problem)
            return 1
        if existing is None or existing['status'] == 'running':
            # Replay only this UUID; uncertain service errors never mint a duplicate run_id.
            options = {"wait_for_publication": False} if connection.split_enabled() else {}
            event['exit_code'] = trigger_etl.execute(pending['month'], run_id=pending['run_id'], **options)
            existing, problem = status(pending['run_id'], pending['month'])
        if existing is None:
            event.update(status='unconfirmed', problem=problem)
            return 1
        event['status'] = existing['status']
        if existing['status'] in ('published', 'superseded', 'ingested'):
            # Advance on durable intake in split mode without relabeling ingestion as published.
            state.update(index=pending['index'] + 1 if pending['mode'] == 'rotate' else 0,
                         revision=pending['revision'], pending=None)
            save(STATE, state)
            event['runner_exit_code'] = 0
            return 0
        if existing['status'] == 'failed':
            state['pending'] = None
            save(STATE, state)
        return 1
    finally:
        event['duration_seconds'] = round(time.monotonic() - start, 3)
        log(event)


# --- CLI ENTRYPOINT ---

# Function to parse --month flags into normalized YYYY-MM text for simulation config
def _parse_month_arg(value):
    return parse_month(value).strftime('%Y-%m')


# Function to dispatch configure, tick, and status actions from CLI or pythonw scheduler
def main():
    p = argparse.ArgumentParser(description='Kendali status simulasi ETL bulanan.')
    p.add_argument('action', choices=('configure', 'tick', 'status'))
    p.add_argument('--mode', choices=('rotate', 'latest', 'custom'), default='rotate')
    p.add_argument('--month', type=_parse_month_arg)
    a = p.parse_args()
    if a.action == 'configure':
        print(json.dumps(configure(a.mode, a.month), indent=2))
        return 0
    if a.action == 'status':
        print(json.dumps({'configuration': load(CONFIG), 'state': load(STATE)}, indent=2))
        return 0
    try:
        # pythonw has no stdout; retain CLI output locally, never secrets.
        with tick_lock(), (DIRECTORY / 'runner.log').open('a', encoding='utf-8') as output, redirect_stdout(output), redirect_stderr(output):
            return tick()
    except OSError as exc:
        log({'event': 'skipped_or_unavailable', 'error': type(exc).__name__})
        return 1
    except (ValueError, httpx.HTTPError, RuntimeError) as exc:
        log({'event': 'error', 'error': type(exc).__name__})
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
