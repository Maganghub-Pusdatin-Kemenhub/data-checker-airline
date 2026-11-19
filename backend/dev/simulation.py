"""One scheduler tick with durable UUID reconciliation. Never a dashboard cache."""
import argparse
import json
import os
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import config
import trigger_etl
from db import connection
from worker import parse_month

DIRECTORY = config.RESULTS_DIR / 'simulation'
CONFIG = DIRECTORY / 'config.json'
STATE = DIRECTORY / 'state.json'


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + str(uuid4()) + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    os.replace(temporary, path)


def load(path, default=None):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


@contextmanager
def tick_lock():
    import msvcrt
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (DIRECTORY / 'tick.lock').open('a+b') as f:
        if f.tell() == 0:
            f.write(b'0'); f.flush()
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def configure(mode, custom=None):
    mappings = {
        '2026-06': config.BACKEND_DIR / 'data' / 'simulation_2026-06.json',
        '2026-07': config.BACKEND_DIR / 'data' / 'simulation_2026-07.json',
        '2026-08': config.DATA_FILE,
    }
    old = load(CONFIG, {})
    mappings.update({k: Path(v) for k, v in old.get('sources', {}).items()})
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


def status(run_id, month):
    headers = {'Authorization': 'Bearer ' + config.ETL_CONTROL_TOKEN}
    with httpx.Client(base_url=config.ETL_BASE_URL, timeout=config.ETL_REQUEST_TIMEOUT_SECONDS) as client:
        options = {"stage": "ingest"} if connection.split_enabled() else {}
        value, problem = trigger_etl._request_status(client, run_id, month, headers,
                                                   config.ETL_REQUEST_TIMEOUT_SECONDS, **options)
    return value, problem


def log(event):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    event['time'] = datetime.now(timezone.utc).isoformat()
    with (DIRECTORY / 'ticks.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps(event) + '\n')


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
        existing, problem = status(pending['run_id'], pending['month'])
        if existing is None and problem not in ('missing',):
            event.update(status='unconfirmed', problem=problem)
            return 1
        if existing is None or existing['status'] == 'running':
            # Replay only this UUID. An unavailable or uncertain service cannot
            # cause a new attempt to be minted on the next tick.
            options = {"wait_for_publication": False} if connection.split_enabled() else {}
            event['exit_code'] = trigger_etl.execute(pending['month'], run_id=pending['run_id'], **options)
            existing, problem = status(pending['run_id'], pending['month'])
        if existing is None:
            event.update(status='unconfirmed', problem=problem)
            return 1
        event['status'] = existing['status']
        if existing['status'] in ('published', 'superseded', 'ingested'):
            # In split mode the schedule advances on durable intake, independent
            # of publication. The logged status never calls ingestion published.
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


def main():
    p = argparse.ArgumentParser(description='Kendali status simulasi ETL bulanan.')
    p.add_argument('action', choices=('configure', 'tick', 'status'))
    p.add_argument('--mode', choices=('rotate', 'latest', 'custom'), default='rotate')
    p.add_argument('--month', type=lambda x: parse_month(x).strftime('%Y-%m'))
    a = p.parse_args()
    if a.action == 'configure':
        print(json.dumps(configure(a.mode, a.month), indent=2)); return 0
    if a.action == 'status':
        print(json.dumps({'configuration': load(CONFIG), 'state': load(STATE)}, indent=2)); return 0
    try:
        # pythonw has no stdout; retain CLI output locally, never secrets.
        with tick_lock(), (DIRECTORY / 'runner.log').open('a', encoding='utf-8') as output, redirect_stdout(output), redirect_stderr(output):
            return tick()
    except OSError as exc:
        log({'event': 'skipped_or_unavailable', 'error': type(exc).__name__}); return 1
    except Exception as exc:  # noqa: BLE001 -- unattended runner records only a safe class name.
        log({'event': 'error', 'error': type(exc).__name__}); return 1


if __name__ == '__main__':
    raise SystemExit(main())
