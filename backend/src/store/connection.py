import os

import mysql.connector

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


# --- CONNECTION HELPERS ---

# Function to classify transient MySQL driver errors, because only connection/lock drops should retry
def is_transient_error(error: BaseException) -> bool:
    return isinstance(error, mysql.connector.Error) and error.errno in TRANSIENT_MYSQL_ERRNOS


# Function to detect whether Split 2-DB env variables are configured, because tests run in both 1-DB and 2-DB modes
def split_enabled() -> bool:
    return bool(os.environ.get("SOURCE_DB_DATABASE") or os.environ.get("DASHBOARD_DB_DATABASE"))


# Function to open a strict UTC MySQL connection for a specific role, because each service uses least-privilege accounts
def connect(role: str = "legacy"):
    prefixes = {
        "legacy": ("MYSQL", "MYSQL"),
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
    if role == "legacy":
        host = os.environ.get("MYSQL_HOST", "127.0.0.1")
        port = int(os.environ.get("MYSQL_PORT", "3306"))
    else:
        host = os.environ.get(f"{prefix}_HOST", "")
        raw_port = os.environ.get(f"{prefix}_PORT", "").strip()
        if not host:
            raise DatabaseConfigurationError(f"Set {prefix}_HOST explicitly.")
        port = int(raw_port) if raw_port.isascii() and raw_port.isdigit() else 0
        if not 1 <= port <= 65535:
            raise DatabaseConfigurationError(f"Set {prefix}_PORT explicitly to a valid TCP port.")

    return mysql.connector.connect(
        host=host, port=port, user=user, password=os.environ.get(f"{account}_PASSWORD", ""),
        database=database, charset="utf8mb4",
        collation="utf8mb4_bin",                # airline codes differ by case/trailing spaces
        autocommit=False, connection_timeout=10,
        time_zone="+00:00",                     # keep all timestamps UTC regardless of host timezone
        sql_mode="STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION",
    )
