import argparse
import json
import re
import shutil
import sys
import time
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import config
import worker


# --- PATHS & PERSISTENCE HELPERS ---

DIRECTORY = config.RESULTS_DIR / 'simulation'
CONFIG = DIRECTORY / 'config.json'
STATE = DIRECTORY / 'state.json'


# Function to write a JSON config or state file, because tick state persists across scheduler runs
def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


# Function to read a JSON config or state file with an optional fallback, because initial runs start without state
def load(path, default=None):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


# Function to take a non-blocking Windows file lock per tick, because overlapping Task Scheduler ticks must skip cleanly
@contextmanager
def tick_lock():
    import msvcrt

    DIRECTORY.mkdir(parents=True, exist_ok=True)
    with (DIRECTORY / 'tick.lock').open('a+b') as lock_file:
        if lock_file.tell() == 0:
            lock_file.write(b'0')
            lock_file.flush()                # seed 1 lock byte for msvcrt byte-range locking

        lock_file.seek(0)
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)


# --- SCHEDULER & TICK ENGINE ---

# Function to copy legacy 202508 and simulation_* exports to hubnet_YYYY-MM.json, because teammates may still have old names
def ensure_standard_export_name(data_dir):
    if not data_dir.is_dir():
        return []
    pairs = [(data_dir / 'dummy_passanger_airlines_export_202508.json', data_dir / config.STANDARD_EXPORT_2026_08_NAME)]
    for legacy_sim in sorted(data_dir.glob('simulation_*.json')):
        pairs.append((legacy_sim, data_dir / ('hubnet_' + legacy_sim.name.removeprefix('simulation_'))))
    copied = []
    for legacy_path, standard_path in pairs:
        if standard_path.is_file() or not legacy_path.is_file():
            continue
        shutil.copy2(legacy_path, standard_path)
        copied.append(standard_path)
    return copied


# Function to discover month source files and reset scheduler state, because mode changes start from a clean slate
def configure(mode, custom=None):
    data_dir = config.DATA_FILE.parent
    ensure_standard_export_name(data_dir)

    mappings = {}
    for path in sorted(data_dir.glob('hubnet_*.json')):
        match = re.fullmatch(r'hubnet_(\d{4}-\d{2})\.json', path.name)
        if match and path.is_file():
            mappings[match.group(1)] = path  # map each discovered YYYY-MM export file

    if not mappings:
        raise ValueError('Sumber simulasi belum tersedia di: ' + str(data_dir))
    if mode == 'custom' and custom not in mappings:
        raise ValueError('Bulan pilihan belum memiliki pemetaan sumber.')

    settings = {
        'mode': mode,
        'month': custom,
        'sources': {k: str(v.resolve()) for k, v in sorted(mappings.items())},
        'simulation': True,
    }
    save(CONFIG, settings)
    save(STATE, {'index': 0})
    return settings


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


# Function to append one structured JSONL tick event for simulation diagnostics, because pythonw runs without a console
def log(event):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    event['time'] = datetime.now(timezone.utc).isoformat()
    with (DIRECTORY / 'ticks.jsonl').open('a', encoding='utf-8') as log_file:
        log_file.write(json.dumps(event) + '\n')


# Function to trigger one scheduled monthly ETL run and advance rotation on success, because ticks run unattended
def tick():
    settings = load(CONFIG)
    if not settings:
        raise ValueError('Pasang konfigurasi simulasi terlebih dahulu.')

    state = load(STATE, {'index': 0})
    month = pick(settings, state)
    event = {
        'event': 'tick',
        'month': month,
        'mode': settings['mode'],
        'started_at_utc': datetime.now(timezone.utc).isoformat(),
        'exit_code': 1,
    }

    start = time.monotonic()
    try:
        exit_code = worker.main(['--month', month, '--hubnet'])
        event['exit_code'] = exit_code

        if exit_code == 0:
            next_index = state.get('index', 0) + 1 if settings['mode'] == 'rotate' else 0
            state['index'] = next_index
            save(STATE, state)

        return exit_code
    finally:
        event['duration_seconds'] = round(time.monotonic() - start, 3)
        log(event)


# --- CLI ENTRYPOINT ---

# Function to parse --month flags into normalized YYYY-MM text, because simulation config expects canonical month keys
def _parse_month_arg(value):
    return worker.parse_month(value).strftime('%Y-%m')


# Function to dispatch configure, status, and tick actions from CLI or pythonw scheduler, because ps1 wraps all three
def main():
    config.load_env(refresh=True)
    parser = argparse.ArgumentParser(description='Kendali status simulasi ETL bulanan.')
    parser.add_argument('action', choices=('configure', 'tick', 'status'))
    parser.add_argument('--mode', choices=('rotate', 'latest', 'custom'), default='rotate')
    parser.add_argument('--month', type=_parse_month_arg)
    args = parser.parse_args()

    if args.action == 'configure':
        print(json.dumps(configure(args.mode, args.month), indent=2))
        return 0

    if args.action == 'status':
        print(json.dumps({'configuration': load(CONFIG), 'state': load(STATE)}, indent=2))
        return 0

    try:
        # pythonw has no stdout; retain CLI output locally, never secrets.
        with (
            tick_lock(),
            (DIRECTORY / 'runner.log').open('a', encoding='utf-8') as output,
            redirect_stdout(output),
            redirect_stderr(output),
        ):
            return tick()
    except OSError as exc:
        log({'event': 'skipped_or_unavailable', 'error': type(exc).__name__, 'detail': str(exc)})
        return 1
    except (ValueError, RuntimeError) as exc:
        log({'event': 'error', 'error': type(exc).__name__, 'detail': str(exc)})
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
