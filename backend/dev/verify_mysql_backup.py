import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import config
from store import connection, write

# --- CONSTANTS & VERIFICATION HELPERS ---

TABLES = ('runs', 'flights', 'flags', 'nationality_entries', 'summaries')
DASHBOARD_TABLES = ('runs', 'flights', 'summaries')
SOURCE_TABLES = ('source_runs', 'source_records')


# Function to resolve expected table list for a DB role, because split dashboards may still carry legacy detail tables
def tables_for_role(conn, role, split):
    if role == 'source':
        return SOURCE_TABLES
    if not split:
        return TABLES
    rows = write.execute(
        conn,
        'SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE()',
    )
    existing = {
        (row[0].decode('ascii') if isinstance(row[0], (bytes, bytearray)) else str(row[0])).lower()
        for row in rows
    }
    legacy_detail = tuple(name for name in ('nationality_entries', 'flags') if name in existing)
    return ('runs', 'flights') + legacy_detail + ('summaries', 'builder_checkpoints')


# Function to normalize MySQL SHOW CREATE TABLE collation text, because defaults differ visually across restores
def _normalize_create_sql(text):
    return text.replace(' CHARACTER SET utf8mb4 COLLATE utf8mb4_bin', ' COLLATE utf8mb4_bin')


# Function to compare DDL and full primary-key-ordered row tuples between source and clone, because byte diffs miss corruption
def verify(source, restored, tables=TABLES):
    counts = {}
    with source.cursor() as a, restored.cursor() as b:
        for table in tables:
            a.execute('SHOW CREATE TABLE `' + table + '`')
            b.execute('SHOW CREATE TABLE `' + table + '`')
            if _normalize_create_sql(a.fetchone()[1]) != _normalize_create_sql(b.fetchone()[1]):
                raise ValueError('Struktur restore berbeda: ' + table)
            # Primary keys give a total order for every table.
            a.execute('SHOW KEYS FROM `' + table + '` WHERE Key_name=\'PRIMARY\'')
            keys = [row[4] for row in sorted(a.fetchall(), key=lambda row: row[3])]
            sql = 'SELECT * FROM `' + table + '` ORDER BY ' + ','.join('`' + key + '`' for key in keys)
            a.execute(sql)
            b.execute(sql)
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


# --- BACKUP & RESTORE RUNNER ---

# Function to acquire the source retention lock around source backup, because purge must pause during dumps
@contextmanager
def retention_lock(source):
    database = write.execute(source, 'SELECT DATABASE()')[0][0]
    name = 'airline-source-retention:' + hashlib.sha256(database.encode()).hexdigest()[:36]
    if write.execute(source, 'SELECT GET_LOCK(%s,0)', (name,))[0][0] != 1:
        raise write.WorkerBusy('Source maintenance is active; retry after services stop.')
    try:
        yield
    finally:
        write.execute(source, 'SELECT RELEASE_LOCK(%s)', (name,))


# Function to execute mysqldump or mysql CLI safely without leaking SQL passwords on failure
def run_mysql_client(args, **streams):
    result = subprocess.run(args, stderr=subprocess.PIPE, **streams)
    if result.returncode:
        # Report only MySQL server code, SQL state, and line number so credentials and data stay hidden.
        error = re.search(rb'\b(?:ERROR|Got error:)\s+([0-9]+)( \([A-Z0-9]{5}\))?( at line [0-9]+)?',
                          result.stderr)
        detail = b''.join(value for value in error.groups() if value).decode('ascii') if error else 'unavailable'
        raise RuntimeError(f'{Path(args[0]).name} returned {result.returncode}. MySQL error: {detail}')


# Function to dump a locked database, load it into a clone schema, and verify row equality
def backup_database(source, role, tables, directory, clone, mysql_bin):
    prefix, account = {'legacy': ('MYSQL', 'MYSQL'), 'source': ('SOURCE_DB', 'SOURCE_DB'),
                       'dashboard_writer': ('DASHBOARD_DB', 'DASHBOARD_DB_WRITER')}[role]
    database = write.execute(source, 'SELECT DATABASE()')[0][0]
    restored = None
    credentials = None
    try:
        # Write temporary option file so passwords never pass via argv.
        fd, credentials = tempfile.mkstemp(suffix='.cnf')
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write('[client]\n')
            for key, env, default in [('host', prefix + '_HOST', '127.0.0.1' if role == 'legacy' else ''),
                                      ('port', prefix + '_PORT', '3306' if role == 'legacy' else ''),
                                      ('user', account + '_USER', ''), ('password', account + '_PASSWORD', '')]:
                raw = os.environ.get(env, default)
                escaped = raw.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\r', '\\r')
                f.write(f'{key}="{escaped}"\n')
        backup = directory / 'database.sql'
        client_options = ['--defaults-file=' + credentials, '--no-login-paths', '--protocol=TCP']
        with backup.open('wb') as output:
            run_mysql_client([str(mysql_bin/'mysqldump.exe'), *client_options,
                            '--single-transaction', '--routines', '--events', '--triggers', '--hex-blob',
                            '--no-tablespaces', '--set-gtid-purged=OFF', database],
                            stdout=output)
        write.execute(source, 'CREATE DATABASE `' + clone + '` CHARACTER SET utf8mb4 COLLATE utf8mb4_bin')
        with backup.open('rb') as input_file:
            run_mysql_client([str(mysql_bin/'mysql.exe'), *client_options, clone],
                             stdin=input_file, stdout=subprocess.DEVNULL)
        restored = connection.connect(role)
        restored.database = clone
        counts = verify(source, restored, tables)
        # Check backup file integrity hash, unrelated to source input/processing reuse digests.
        with backup.open('rb') as f:
            digest = hashlib.file_digest(f, 'sha256').hexdigest()
        return {'database': database, 'restore_schema': clone, 'counts': counts,
                'all_typed_rows_equal': True, 'ddl_equivalent': True,
                'backup_bytes': backup.stat().st_size, 'backup_sha256': digest}
    finally:
        if restored is not None:
            restored.close()
        if credentials:
            Path(credentials).unlink(missing_ok=True)


# --- ENTRYPOINT ---

# Function to lock active databases, run verified backups, and save JSON verification receipts
def main():
    p = argparse.ArgumentParser(description='Backup penuh dan uji restore. Hentikan layanan dan scheduler terlebih dahulu.')
    p.add_argument('--mysql-bin', type=Path, default=Path(r'C:\Program Files\MySQL\MySQL Server 8.4\bin'))
    a = p.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    directory = config.RESULTS_DIR / 'simulation-backups' / stamp
    directory.mkdir(parents=True, exist_ok=False)
    split = connection.split_enabled()
    with ExitStack() as stack:
        roles = ('source', 'dashboard_writer') if split else ('legacy',)
        databases = {}
        for role in roles:
            conn = connection.connect(role)
            stack.callback(conn.close)
            stack.enter_context(write.worker_lock(conn))
            if role == 'source':
                stack.enter_context(retention_lock(conn))
            table = 'source_runs' if role == 'source' else 'runs'
            if write.execute(conn, "SELECT 1 FROM " + table + " WHERE status='running' LIMIT 1"):
                raise ValueError('Masih ada run running. Tunggu atau pulihkan sebelum backup.')
            databases[role] = conn
        receipt = {}
        for role, conn in databases.items():
            target = directory / role if split else directory
            target.mkdir(exist_ok=True)
            tables = tables_for_role(conn, role, split)
            # Keep InnoDB's full filepath within Windows path limits.
            prefix = {'legacy': 'airline_sim_restore_', 'source': 'restore_s_', 'dashboard_writer': 'restore_d_'}[role]
            clone = prefix + stamp.lower()
            receipt[role] = backup_database(conn, role, tables, target, clone, a.mysql_bin)
        result = {'format': 'cqrs-backup-v1', 'databases': receipt,
                  'all_typed_rows_equal': True, 'ddl_equivalent': True} if split else receipt['legacy']
        (directory/'verification.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps(result))
        print('Receipt: ' + str(directory/'verification.json'))


if __name__ == '__main__':
    main()
