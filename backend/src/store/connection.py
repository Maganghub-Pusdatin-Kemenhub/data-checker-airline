import hashlib
import os
import time

import mysql.connector
from mysql.connector import pooling

import config  # noqa: F401 - loads backend/.env on import
from store.errors import DatabaseConfigurationError

# --- ERRORS & CONSTANTS ---


# Only retry disconnects, deadlocks, and lock waits; bad SQL or bad data must crash immediately
TRANSIENT_MYSQL_ERRNOS = frozenset({
    1040, 1042, 1043, 1047,                         # server busy or handshake failure
    1152, 1153, 1157, 1158, 1159, 1160, 1161,       # aborted connection / packet errors
    1205, 1213, 1290,                               # lock wait timeout, deadlock, read-only
    2002, 2003, 2005, 2006, 2013, 2055,             # client disconnect / unreachable host
})
_DEFAULT_READ_POOL_SIZE = 8
_POOL_WAIT_SECONDS = 10.0


# --- CONNECTION HELPERS ---

# Function to classify transient MySQL driver errors, because only connection/lock drops should retry
def is_transient_error(error: BaseException) -> bool:
    return isinstance(error, mysql.connector.Error) and error.errno in TRANSIENT_MYSQL_ERRNOS


# Function to parse the dashboard read pool size, because invalid values must fail loudly at startup
def _env_pool_size() -> int:
    raw = os.environ.get("DASHBOARD_DB_POOL_SIZE")
    if raw is None or not raw.strip():
        return _DEFAULT_READ_POOL_SIZE
    try:
        size = int(raw.strip())
    except ValueError as exc:
        raise DatabaseConfigurationError("DASHBOARD_DB_POOL_SIZE harus berupa bilangan bulat 1..32.") from exc
    if not 1 <= size <= pooling.CNX_POOL_MAXSIZE:
        raise DatabaseConfigurationError(
            f"DASHBOARD_DB_POOL_SIZE harus antara 1 dan {pooling.CNX_POOL_MAXSIZE}."
        )
    return size


# Function to derive a deterministic MySQL pool name from target settings, because each config gets its own pool
def _read_pool_name(params: dict[str, object], pool_size: int) -> str:
    key = f"{params['host']}:{params['port']}:{params['user']}:{params['database']}:{pool_size}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"read_{digest}"


# Function to clear cached MySQL read pools, because tests isolate runs across disposable databases
def reset_read_pools() -> None:
    with pooling.CONNECTION_POOL_LOCK:
        for pool in list(pooling._CONNECTION_POOLS.values()):
            while not pool._cnx_queue.empty():
                try:
                    cnx = pool._cnx_queue.get_nowait()
                    cnx.close()
                except Exception:
                    break
        pooling._CONNECTION_POOLS.clear()


# Function to borrow a pooled read connection with brief wait on burst saturation, because MySQLConnectionPool fails immediately when empty
def _connect_read_pooled(params: dict[str, object]):
    pool_size = _env_pool_size()
    pool_name = _read_pool_name(params, pool_size)
    deadline = time.monotonic() + _POOL_WAIT_SECONDS
    while True:
        try:
            return mysql.connector.connect(
                pool_name=pool_name,
                pool_size=pool_size,
                pool_reset_session=False,       # keep UTC time_zone and sql_mode without extra round-trips
                **params,
            )
        except mysql.connector.PoolError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


# Function to open a strict UTC MySQL connection for a specific role, because each service uses least-privilege accounts
def connect(role: str):
    prefixes = {
        "source": ("SOURCE_DB", "SOURCE_DB"),
        "source_read": ("SOURCE_DB", "SOURCE_DB_READER"),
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

    # This part resolves host and validates TCP port before dialing MySQL
    host = os.environ.get(f"{prefix}_HOST", "")
    raw_port = os.environ.get(f"{prefix}_PORT", "").strip()
    if not host:
        raise DatabaseConfigurationError(f"Set {prefix}_HOST explicitly.")
    port = int(raw_port) if raw_port.isascii() and raw_port.isdigit() else 0
    if not 1 <= port <= 65535:
        raise DatabaseConfigurationError(f"Set {prefix}_PORT explicitly to a valid TCP port.")

    params = {
        "host": host, "port": port, "user": user, "password": os.environ.get(f"{account}_PASSWORD", ""),
        "database": database, "charset": "utf8mb4",
        "collation": "utf8mb4_bin",                # airline codes differ by case/trailing spaces
        "autocommit": False, "connection_timeout": 10,
        "time_zone": "+00:00",                     # keep all timestamps UTC regardless of host timezone
        "sql_mode": "STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION",
    }
    if role == "read":
        return _connect_read_pooled(params)
    return mysql.connector.connect(**params)
