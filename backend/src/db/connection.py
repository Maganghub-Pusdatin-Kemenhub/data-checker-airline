"""Explicit MySQL connection; no schema creation or credential logging."""

import os

import config  # Loads backend/.env using the existing project convention.
import mysql.connector


class DatabaseConfigurationError(ValueError):
    """Required MySQL database/user settings are absent."""


TRANSIENT_MYSQL_ERRNOS = frozenset({
    1040, 1042, 1043, 1047, 1152, 1153, 1157, 1158, 1159, 1160, 1161,
    1205, 1213, 1290, 2002, 2003, 2005, 2006, 2013, 2055,
})


def is_transient_error(error):
    return isinstance(error, mysql.connector.Error) and error.errno in TRANSIENT_MYSQL_ERRNOS


def split_enabled():
    return bool(os.environ.get("SOURCE_DB_DATABASE") or os.environ.get("DASHBOARD_DB_DATABASE"))


def connect(role="legacy"):
    prefixes = {"legacy": ("MYSQL", "MYSQL"),
                "source": ("SOURCE_DB", "SOURCE_DB"),
                "source_read": ("SOURCE_DB", "SOURCE_DB_READER"),
                "read": ("DASHBOARD_DB", "DASHBOARD_DB"),
                "dashboard_writer": ("DASHBOARD_DB", "DASHBOARD_DB_WRITER")}
    prefix, account = prefixes[role]
    database = os.environ.get(f"{prefix}_DATABASE", "")
    user = os.environ.get(f"{account}_USER", "")
    if not database or not user:
        raise DatabaseConfigurationError(
            f"Set {prefix}_DATABASE dan {account}_USER di {config.BACKEND_DIR / '.env'} atau environment."
        )
    if role == "legacy":
        host = os.environ.get("MYSQL_HOST", "127.0.0.1")
        port = int(os.environ.get("MYSQL_PORT", "3306"))
    else:
        host = os.environ.get(f"{prefix}_HOST", "")
        raw_port = os.environ.get(f"{prefix}_PORT", "")
        if not host:
            raise DatabaseConfigurationError(f"Set {prefix}_HOST explicitly.")
        try:
            port = int(raw_port)
        except (TypeError, ValueError):
            raise DatabaseConfigurationError(f"Set {prefix}_PORT explicitly to a valid TCP port.") from None
        if not 1 <= port <= 65535:
            raise DatabaseConfigurationError(f"Set {prefix}_PORT explicitly to a valid TCP port.")
    return mysql.connector.connect(
        host=host, port=port,
        user=user, password=os.environ.get(f"{account}_PASSWORD", ""),
        database=database, charset="utf8mb4", collation="utf8mb4_bin",
        autocommit=False, connection_timeout=10,
        time_zone="+00:00", sql_mode="STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION",
    )
