"""Explicit MySQL connection; no schema creation or credential logging."""

import os

import mysql.connector

import config  # Loads backend/.env using the existing project convention.


class DatabaseConfigurationError(ValueError):
    """Required MySQL database/user settings are absent."""


def split_enabled():
    return bool(os.environ.get("CHECK_DB_DATABASE") or os.environ.get("READ_DB_DATABASE"))


def connect(role="legacy"):
    prefix = {"legacy": "MYSQL", "check": "CHECK_DB", "read": "READ_DB",
              "publisher": "READ_DB"}[role]
    account = "READ_DB_WRITER" if role == "publisher" else prefix
    database = os.environ.get(f"{prefix}_DATABASE", "")
    user = os.environ.get(f"{account}_USER", "")
    if not database or not user:
        raise DatabaseConfigurationError(
            f"Set {prefix}_DATABASE dan {account}_USER di {config.BACKEND_DIR / '.env'} atau environment."
        )
    return mysql.connector.connect(
        host=os.environ.get(f"{prefix}_HOST", "127.0.0.1"),
        port=int(os.environ.get(f"{prefix}_PORT", "3306")),
        user=user, password=os.environ.get(f"{account}_PASSWORD", ""),
        database=database, charset="utf8mb4", collation="utf8mb4_bin",
        autocommit=False, connection_timeout=10,
        time_zone="+00:00", sql_mode="STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION",
    )
