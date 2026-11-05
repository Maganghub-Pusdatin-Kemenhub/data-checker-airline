"""Add a result tombstone without deleting rows or changing legacy ownership."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import connection, write


def migrate(conn):
    with write.worker_lock(conn):
        if write.execute(conn, "SELECT 1 FROM runs WHERE status='running' LIMIT 1"):
            raise ValueError('Masih ada run running. Pulihkan atau tunggu sebelum migrasi.')
        columns = write.execute(conn, """SELECT COLUMN_TYPE,IS_NULLABLE FROM information_schema.columns
            WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='runs'
            AND COLUMN_NAME='payload_deleted_at'""")
        if not columns:
            write.execute(conn, 'ALTER TABLE runs ADD COLUMN payload_deleted_at DATETIME(6) NULL AFTER result_run_id')
        elif columns[0] != ('datetime(6)', 'YES'):
            raise ValueError('Kolom penanda sudah ada dengan tipe berbeda. Periksa schema sebelum migrasi.')
        conn.commit()


def main():
    parser = argparse.ArgumentParser(description='Tambah penanda hasil diganti setelah backup dan restore diverifikasi.')
    parser.add_argument('--backup-verification', required=True, type=Path)
    args = parser.parse_args()
    receipt = json.loads(args.backup_verification.read_text(encoding='utf-8'))
    conn = connection.connect()
    try:
        database = write.execute(conn, 'SELECT DATABASE()')[0][0]
        if database not in (receipt.get('database'), receipt.get('restore_schema')):
            raise ValueError('Receipt bukan untuk database ini.')
        if not receipt.get('all_typed_rows_equal') or not receipt.get('ddl_equivalent'):
            raise ValueError('Restore belum diverifikasi penuh.')
        backup = args.backup_verification.with_name('database.sql')
        if not backup.is_file() or backup.stat().st_size != receipt.get('backup_bytes'):
            raise ValueError('Berkas backup tidak cocok dengan receipt.')
        with backup.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != receipt.get('backup_sha256'):
                raise ValueError('Integritas backup tidak cocok dengan receipt.')
        migrate(conn)
        print('Migrasi penanda hasil selesai: ' + database)
    finally:
        conn.close()


if __name__ == '__main__':
    main()
