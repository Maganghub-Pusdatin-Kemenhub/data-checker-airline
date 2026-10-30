"""Explicit MySQL connection; no schema creation or credential logging."""

import os

import mysql.connector

import config  # Loads backend/.env using the existing project convention.


class DatabaseConfigurationError(ValueError):
    """Required MySQL database/user settings are absent."""


def connect():
    database = os.environ.get("MYSQL_DATABASE", "")
    user = os.environ.get("MYSQL_USER", "")
    if not database or not user:
        raise DatabaseConfigurationError(
            f"Set MYSQL_DATABASE dan MYSQL_USER di {config.BACKEND_DIR / '.env'} atau environment."
        )
    return mysql.connector.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=user, password=os.environ.get("MYSQL_PASSWORD", ""),
        database=database, charset="utf8mb4", collation="utf8mb4_bin",
        autocommit=False, connection_timeout=10,
        time_zone="+00:00", sql_mode="STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION",
    )
