"""Full SQL backup and retained restore with typed row verification."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import config
from db import connection, write

TABLES = ('runs', 'flights', 'flags', 'nationality_entries', 'summaries')


def verify(source, restored):
    counts = {}
    with source.cursor() as a, restored.cursor() as b:
        for table in TABLES:
            a.execute('SHOW CREATE TABLE `' + table + '`')
            b.execute('SHOW CREATE TABLE `' + table + '`')
            normalize = lambda text: text.replace(' CHARACTER SET utf8mb4 COLLATE utf8mb4_bin', ' COLLATE utf8mb4_bin')
            if normalize(a.fetchone()[1]) != normalize(b.fetchone()[1]):
                raise ValueError('Struktur restore berbeda: ' + table)
            # Primary keys give a total order for every table.
            a.execute('SHOW KEYS FROM `' + table + '` WHERE Key_name=\'PRIMARY\'')
            keys = [row[4] for row in sorted(a.fetchall(), key=lambda row: row[3])]
            sql = 'SELECT * FROM `' + table + '` ORDER BY ' + ','.join('`' + key + '`' for key in keys)
            a.execute(sql); b.execute(sql)
            count = 0
            while True:
                left, right = a.fetchmany(500), b.fetchmany(500)
                if left != right:
                    raise ValueError('Isi restore berbeda: ' + table)
                if not left:
                    break
                count += len(left)
            counts[table] = count
    return counts


def main():
    p = argparse.ArgumentParser(description='Backup penuh dan uji restore. Hentikan layanan dan scheduler terlebih dahulu.')
    p.add_argument('--mysql-bin', type=Path, default=Path(r'C:\Program Files\MySQL\MySQL Server 8.4\bin'))
    a = p.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    directory = config.RESULTS_DIR / 'simulation-backups' / stamp
    directory.mkdir(parents=True, exist_ok=False)
    database = os.environ['MYSQL_DATABASE']
    clone = 'airline_sim_restore_' + stamp.lower()
    source = connection.connect()
    restored = None
    credentials = None
    try:
        with write.worker_lock(source):
            if write.execute(source, "SELECT 1 FROM runs WHERE status='running' LIMIT 1"):
                raise ValueError('Masih ada run running. Tunggu atau pulihkan sebelum backup.')
            fd, credentials = tempfile.mkstemp(suffix='.cnf')
            def quote(value):
                return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\r', '\\r') + '"'
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write('[client]\n')
                for key, env, default in [('host','MYSQL_HOST','127.0.0.1'),('port','MYSQL_PORT','3306'),('user','MYSQL_USER',''),('password','MYSQL_PASSWORD','')]:
                    f.write(key + '=' + quote(os.environ.get(env, default)) + '\n')
            backup = directory / 'database.sql'
            with backup.open('wb') as output:
                subprocess.run([str(a.mysql_bin/'mysqldump.exe'), '--defaults-extra-file='+credentials,
                                '--single-transaction', '--routines', '--events', '--triggers', '--hex-blob',
                                '--no-tablespaces', '--set-gtid-purged=OFF', database],
                               stdout=output, stderr=subprocess.PIPE, check=True)
            write.execute(source, 'CREATE DATABASE `' + clone + '` CHARACTER SET utf8mb4 COLLATE utf8mb4_bin')
            with backup.open('rb') as input_file:
                subprocess.run([str(a.mysql_bin/'mysql.exe'), '--defaults-extra-file='+credentials, clone],
                               stdin=input_file, capture_output=True, check=True)
            os.environ['MYSQL_DATABASE'] = clone
            try:
                restored = connection.connect()
            finally:
                os.environ['MYSQL_DATABASE'] = database
            counts = verify(source, restored)
            # This hash checks backup integrity, never source equality or reuse.
            with backup.open('rb') as f:
                digest = hashlib.file_digest(f, 'sha256').hexdigest()
            receipt = {'database': database, 'restore_schema': clone, 'counts': counts,
                       'all_typed_rows_equal': True, 'ddl_equivalent': True,
                       'backup_bytes': backup.stat().st_size, 'backup_sha256': digest}
            (directory/'verification.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
            print(json.dumps(receipt))
            print('Receipt: ' + str(directory/'verification.json'))
    finally:
        source.close()
        if restored is not None:
            restored.close()
        if credentials:
            Path(credentials).unlink(missing_ok=True)


if __name__ == '__main__':
    main()
