"""Derive development months from the existing August export, without hashes."""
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


def derive(records, target):
    year, month = map(int, target.split('-'))
    last_day = calendar.monthrange(year, month)[1]
    result = []
    for row in records:
        raw = row.get('FLT_DATE')
        if not isinstance(raw, str) or not raw.startswith('2026-08-'):
            raise ValueError('Generator hanya menerima sumber Agustus 2026 bertanggal terbaca.')
        source_date = datetime.fromisoformat(raw)
        match = re.fullmatch(r'(.+\.)(\d+)', str(row.get('id', '')))
        ref = str(row.get('ref_id', ''))
        if not match or not re.fullmatch(r'\d{13}', ref):
            raise ValueError('Bentuk id/ref_id sumber tidak dikenali.')
        # Validate timestamps even on rows omitted from a shorter month.
        datetime.fromtimestamp(int(match[2]), timezone.utc)
        datetime.fromtimestamp(int(ref) / 1000, timezone.utc)
        if source_date.day > last_day:
            continue
        destination = source_date.replace(year=year, month=month)
        seconds = (destination.date() - source_date.date()).days * 86400
        item = deepcopy(row)
        item['FLT_DATE'] = destination.strftime('%Y-%m-%d') + raw[10:]
        item['id'] = match[1] + str(int(match[2]) + seconds)
        shifted_ref = int(ref) + seconds * 1000
        item['ref_id'] = str(shifted_ref) if isinstance(row['ref_id'], str) else shifted_ref
        result.append(item)
    return result


def generate(source, directory, replace=False):
    records = json.loads(source.read_text(encoding='utf-8'))
    if not isinstance(records, list) or not records:
        raise ValueError('Sumber harus daftar berisi rekaman.')
    outputs = []
    for month in ('2026-06', '2026-07'):
        rows = derive(records, month)
        path = directory / ('simulation_' + month + '.json')
        content = (json.dumps(rows, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        if path.exists() and path.read_bytes() != content and not replace:
            raise ValueError('Keluaran berbeda sudah ada. Gunakan --replace secara eksplisit: ' + str(path))
        outputs.append((path, content, len(rows), month))
    directory.mkdir(parents=True, exist_ok=True)
    for path, content, count, month in outputs:
        if not path.exists() or path.read_bytes() != content:
            path.write_bytes(content)
        print(json.dumps({'month': month, 'rows': count, 'path': str(path), 'simulation': True}))


def main():
    p = argparse.ArgumentParser(description='Buat sumber simulasi Juni/Juli dari Agustus.')
    p.add_argument('--source', type=Path, default=config.DATA_FILE)
    p.add_argument('--output-dir', type=Path, default=config.BACKEND_DIR / 'data')
    p.add_argument('--replace', action='store_true')
    a = p.parse_args()
    generate(a.source, a.output_dir, a.replace)


if __name__ == '__main__':
    main()
