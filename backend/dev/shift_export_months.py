import argparse
import calendar
import json
import re
import sys
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import config


# --- HELPERS ---

# Function to extract the single YYYY-MM prefix from the first record, because simulated months shift relative to it
def _detect_source_month(records):
    raw = records[0].get('FLT_DATE')
    match = re.match(r'^(\d{4}-\d{2})-', raw) if isinstance(raw, str) else None
    if not match:
        raise ValueError('Sumber harus berisi rekaman dengan FLT_DATE bertanggal YYYY-MM-DD.')
    return match.group(1)


# Function to compute prior YYYY-MM strings before source_ym, because default simulations populate earlier months
def _prior_months(source_ym, count=2):
    year, month = map(int, source_ym.split('-'))
    total = year * 12 + (month - 1)
    return tuple(
        f'{(total - step) // 12:04d}-{(total - step) % 12 + 1:02d}'
        for step in range(count, 0, -1)
    )


# --- DERIVATION & GENERATOR ---

# Function to shift every record date, id, and ref_id into the target month, because realistic exports require consistent IDs
def derive(records, target):
    if not records:
        return []

    source_ym = _detect_source_month(records)
    source_prefix = source_ym + '-'
    year, month = map(int, target.split('-'))
    last_day = calendar.monthrange(year, month)[1]
    result = []

    for row in records:
        # This part validates date, id, and ref_id formats before shifting, because broken source rows must fail loudly
        raw = row.get('FLT_DATE')
        if not isinstance(raw, str) or not raw.startswith(source_prefix):
            raise ValueError(f'Semua rekaman sumber harus berada pada bulan {source_ym}.')

        source_date = datetime.fromisoformat(raw)
        match = re.fullmatch(r'(.+\.)(\d+)', str(row.get('id', '')))
        ref = str(row.get('ref_id', ''))
        if not match or not re.fullmatch(r'\d{13}', ref):
            raise ValueError('Bentuk id/ref_id sumber tidak dikenali.')

        # Validate timestamps even on rows omitted from a shorter month.
        datetime.fromtimestamp(int(match[2]), timezone.utc)
        datetime.fromtimestamp(int(ref) / 1000, timezone.utc)

        if source_date.day > last_day:
            continue                              # skip days like Feb 30 that do not exist in target month

        # This part shifts FLT_DATE, epoch-second id suffix, and epoch-ms ref_id by the day delta
        destination = source_date.replace(year=year, month=month)
        seconds = (destination.date() - source_date.date()).days * 86400
        item = deepcopy(row)
        item['FLT_DATE'] = destination.strftime('%Y-%m-%d') + raw[10:]
        item['id'] = match[1] + str(int(match[2]) + seconds)
        shifted_ref = int(ref) + seconds * 1000
        item['ref_id'] = str(shifted_ref) if isinstance(row['ref_id'], str) else shifted_ref
        result.append(item)

    return result


# Function to write derived simulation JSON files idempotently, because existing files require explicit --replace
def generate(source, directory, replace=False, targets=None):
    records = json.loads(source.read_text(encoding='utf-8'))
    if not isinstance(records, list) or not records:
        raise ValueError('Sumber harus daftar berisi rekaman.')

    months = tuple(targets) if targets else _prior_months(_detect_source_month(records), 2)
    outputs = []

    # This part builds and verifies all target outputs first, because partial failure must not overwrite files on disk
    for month in months:
        rows = derive(records, month)
        path = directory / ('hubnet_' + month + '.json')
        content = (json.dumps(rows, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        existing = path.read_bytes() if path.exists() else None
        needs_write = existing != content
        if existing is not None and needs_write and not replace:
            raise ValueError('Keluaran berbeda sudah ada. Gunakan --replace secara eksplisit: ' + str(path))
        outputs.append((path, content, needs_write, len(rows), month))

    directory.mkdir(parents=True, exist_ok=True)
    for path, content, needs_write, count, month in outputs:
        if needs_write:
            path.write_bytes(content)
        print(json.dumps({'month': month, 'rows': count, 'path': str(path), 'simulation': True}))


# Function to parse CLI flags and generate simulated monthly exports, because local dev needs multi-month fixtures
def main():
    parser = argparse.ArgumentParser(description='Buat sumber simulasi bulan lain dari satu ekspor JSON.')
    parser.add_argument('--source', type=Path, default=config.DATA_FILE)
    parser.add_argument('--output-dir', type=Path, default=config.BACKEND_DIR / 'data')
    parser.add_argument('--targets', nargs='+', help='Daftar bulan target YYYY-MM (default: 2 bulan sebelum sumber).')
    parser.add_argument('--replace', action='store_true')
    args = parser.parse_args()

    config.ensure_standard_export_name(args.source.parent)
    generate(args.source, args.output_dir, args.replace, args.targets)


if __name__ == '__main__':
    main()
