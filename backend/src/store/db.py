import hashlib
import logging
import os
import time
from typing import Any, cast

import mysql.connector
from mysql.connector import pooling

import config

logger = logging.getLogger(__name__)

# --- EXCEPTIONS & CONSTANTS ---


class DatabaseConfigurationError(ValueError):
    pass


class WorkerBusy(RuntimeError):
    pass


class RunConflict(RuntimeError):
    pass


class InvalidQuery(ValueError):
    pass


class MissingReport(LookupError):
    pass


class ReplacedReport(LookupError):
    pass


_DEFAULT_READ_POOL_SIZE = 8
_POOL_WAIT_SECONDS = 10.0


# --- CONNECTIONS & POOLS ---

# Function to clear cached MySQL read pools, because tests isolate runs across disposable databases
def reset_read_pools() -> None:
    pool_mod = cast(Any, pooling)
    with pool_mod.CONNECTION_POOL_LOCK:
        for pool in list(pool_mod._CONNECTION_POOLS.values()):
            while not pool._cnx_queue.empty():
                try:
                    pool._cnx_queue.get_nowait().close()
                except Exception:
                    break
        pool_mod._CONNECTION_POOLS.clear()


# Function to open a strict UTC MySQL connection for a specific role, because each service uses least-privilege accounts
def connect(role: str) -> Any:
    config.load_env()
    prefixes = {
        "source": ("SOURCE_DB", "SOURCE_DB"),
        "read": ("DASHBOARD_DB", "DASHBOARD_DB"),
        "dashboard_writer": ("DASHBOARD_DB", "DASHBOARD_DB_WRITER"),
    }
    prefix, account = prefixes[role]
    database = os.environ.get(f"{prefix}_DATABASE", "")
    user = os.environ.get(f"{account}_USER", "")
    if not database or not user:
        raise DatabaseConfigurationError(
            f"Set {prefix}_DATABASE dan {account}_USER di {config.BACKEND_DIR / '.env'} atau environment."
        )

    host = os.environ.get(f"{prefix}_HOST", "")
    raw_port = os.environ.get(f"{prefix}_PORT", "").strip()
    if not host:
        raise DatabaseConfigurationError(f"Set {prefix}_HOST explicitly.")
    port = int(raw_port) if raw_port.isascii() and raw_port.isdigit() else 0
    if not 1 <= port <= 65535:
        raise DatabaseConfigurationError(f"Set {prefix}_PORT explicitly to a valid TCP port.")

    params: dict[str, Any] = {
        "host": host, "port": port, "user": user, "password": os.environ.get(f"{account}_PASSWORD", ""),
        "database": database, "charset": "utf8mb4", "collation": "utf8mb4_bin",
        "autocommit": False, "connection_timeout": 10,
        "time_zone": "+00:00", "sql_mode": "STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION",
    }
    if role != "read":
        return mysql.connector.connect(**params)

    raw_size = os.environ.get("DASHBOARD_DB_POOL_SIZE")
    if raw_size is None or not raw_size.strip():
        pool_size = _DEFAULT_READ_POOL_SIZE
    else:
        try:
            pool_size = int(raw_size.strip())
        except ValueError as exc:
            raise DatabaseConfigurationError("DASHBOARD_DB_POOL_SIZE harus berupa bilangan bulat 1..32.") from exc
        if not 1 <= pool_size <= pooling.CNX_POOL_MAXSIZE:
            raise DatabaseConfigurationError(f"DASHBOARD_DB_POOL_SIZE harus antara 1 dan {pooling.CNX_POOL_MAXSIZE}.")

    key = f"{host}:{port}:{user}:{database}:{pool_size}"
    pool_name = f"read_{hashlib.sha256(key.encode('utf-8')).hexdigest()[:16]}"
    deadline = time.monotonic() + _POOL_WAIT_SECONDS
    while True:
        try:
            return mysql.connector.connect(pool_name=pool_name, pool_size=pool_size, pool_reset_session=False, **params)
        except mysql.connector.PoolError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


# --- SQL & LOCK HELPERS ---

# Function to execute one query or batch statement on a cursor, because callers share result-fetching rules
def execute(conn: Any, sql: str, params: Any = (), many: bool = False) -> list[Any]:
    with conn.cursor() as cur:
        if many:
            if params:
                cur.executemany(sql, params)
        else:
            cur.execute(sql, params)
        rows: list[Any] = cur.fetchall() if cur.with_rows else []
        return rows


# Function to derive the schema-scoped MySQL worker lock name, because parallel test DBs share one MySQL server
def lock_name(conn: Any) -> str:
    database = str(execute(conn, "SELECT DATABASE()")[0][0])
    return "airline-worker:" + hashlib.sha256(database.encode()).hexdigest()[:48]


# Function to acquire the exclusive MySQL GET_LOCK on a connection, because concurrent cron ticks must skip cleanly
def acquire_lock(conn: Any) -> str:
    name = lock_name(conn)
    if execute(conn, "SELECT GET_LOCK(%s, 0)", (name,))[0][0] != 1:
        raise WorkerBusy("Worker lain masih berjalan; coba lagi setelah selesai.")
    return name


# Function to verify the current session still holds the worker lock, because lost connections void write authority
def assert_lock(conn: Any) -> None:
    held = execute(conn, "SELECT IS_USED_LOCK(%s) = CONNECTION_ID()", (lock_name(conn),))[0][0]
    if held != 1:
        raise RuntimeError("Koneksi ini tidak memegang pengunci worker.")


# Function to roll back uncommitted work and release the MySQL worker lock in finally blocks
def release_lock(conn: Any, name: str) -> None:
    try:
        conn.rollback()
        execute(conn, "SELECT RELEASE_LOCK(%s)", (name,))
    except (mysql.connector.Error, OSError) as cleanup_exc:
        logger.warning("Worker lock cleanup skipped (%s).", type(cleanup_exc).__name__)
