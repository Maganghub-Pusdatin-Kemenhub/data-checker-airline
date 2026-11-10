"""Copy the legacy database into two empty databases without updating legacy data."""

import argparse
from contextlib import closing
from uuid import UUID

from db import connection, split, write


def run_id(value):
    return UUID(value).bytes if isinstance(value, str) else value


def copy_runs(rows, target):
    by_id = {row[0]: row for row in rows}
    records = []
    for row in rows:
        owner = by_id.get(row[13])
        if row[13] and (not owner or owner[1] != row[1] or owner[13] is not None
                        or owner[0] == row[0] or owner[10] != row[10]):
            raise ValueError("Rujukan pemilik hasil tidak sah.")
        records.append((run_id(row[0]), *row[1:13], None, *row[14:]))
    split.insert(target, "runs", split.RUN_COLUMNS, records)
    for row in rows:
        if row[13]:
            write.execute(target, "UPDATE runs SET result_run_id=%s WHERE run_id=%s",
                          (run_id(row[13]), run_id(row[0])))


def copy_table(legacy, check, table, columns, identity):
    order = {"flights": "row_no", "flags": "row_no,flag_code",
             "nationality_entries": "row_no,entry_no", "summaries": "summary_key"}[table]
    with legacy.cursor() as cur:
        cur.execute(f"SELECT {columns} FROM {table} WHERE run_id=%s ORDER BY {order}", (identity,))
        def records():
            for row in cur:
                values = (*row[1:-1], split.archive(row[-1])) if table == "flights" else row[1:]
                yield (run_id(identity), *values)
        count = split.insert(check, table, columns, records())
    split.verify_count(check, table, run_id(identity), count)


def require_empty(target, tables):
    for table in ("runs", *tables):
        if write.execute(target, f"SELECT 1 FROM {table} LIMIT 1"):
            raise ValueError("Database tujuan harus kosong.")


def fill_dashboard(check, dashboard, runs):
    copy_runs(runs, dashboard)
    write.execute(dashboard, "UPDATE runs SET status_updated_at=COALESCE(finished_at,started_at)")
    for row in runs:
        if row[3] == "running":
            continue
        storage_id = run_id(row[0])
        count = write.execute(check, "SELECT COUNT(*) FROM flights WHERE run_id=%s", (storage_id,))[0][0]
        if count:
            if row[13] or row[14] or row[3] not in ("published", "superseded"):
                raise ValueError("Payload tidak memiliki pemilik yang sah.")
            groups, flights, details, summaries, digest = split.projection(check, storage_id, row[-1])
            split.insert_projection(dashboard, storage_id, groups, flights, details, summaries)
            write.execute(dashboard, "UPDATE runs SET publication_digest=%s WHERE run_id=%s",
                          (digest, storage_id))
        elif row[3] in ("published", "superseded") and row[14] is None and row[13] is None:
            raise ValueError("Payload versi aktif tidak ditemukan.")


def migrate(legacy, check, dashboard):
    legacy.start_transaction(isolation_level="REPEATABLE READ", consistent_snapshot=True, readonly=True)
    with write.worker_lock(check), write.worker_lock(dashboard):
        require_empty(check, split.SOURCE_TABLES)
        require_empty(dashboard, split.READ_TABLES)
        runs = write.execute(legacy, f"SELECT {split.RUN_COLUMNS} FROM runs ORDER BY started_at,run_id")
        if any(row[3] == "running" for row in runs):
            raise ValueError("Hentikan worker dan selesaikan run sebelum migrasi.")
        copy_runs(runs, check)
        write.execute(check, """UPDATE runs SET publication_state='published'
            WHERE status IN ('published','superseded')""")
        for row in runs:
            identity = row[0]
            for table, columns in (
                ("flights", split.FLIGHT_COLUMNS),
                ("nationality_entries", split.NATIONALITY_COLUMNS),
                ("flags", "run_id,row_no,flag_code"),
                ("summaries", split.SUMMARY_COLUMNS),
            ):
                copy_table(legacy, check, table, columns, identity)
        fill_dashboard(check, dashboard, runs)
        check.commit()
        dashboard.commit()


def rebuild_dashboard(check, dashboard):
    with write.worker_lock(check), write.worker_lock(dashboard):
        require_empty(dashboard, split.READ_TABLES)
        runs = write.execute(check, f"SELECT {split.RUN_COLUMNS} FROM runs ORDER BY started_at,run_id")
        fill_dashboard(check, dashboard, runs)
        dashboard.commit()


def main():
    parser = argparse.ArgumentParser(description="Siapkan database dashboard dari hasil pemeriksaan.")
    parser.add_argument("--rebuild-dashboard", action="store_true",
                        help="Bangun ulang tujuan kosong dari database pemeriksaan.")
    args = parser.parse_args()
    with closing(connection.connect("check")) as check, closing(connection.connect("publisher")) as dashboard:
        if args.rebuild_dashboard:
            rebuild_dashboard(check, dashboard)
        else:
            with closing(connection.connect()) as legacy:
                migrate(legacy, check, dashboard)
    print("Penyalinan selesai. Verifikasi respons sebelum mengalihkan API.")


if __name__ == "__main__":
    main()
