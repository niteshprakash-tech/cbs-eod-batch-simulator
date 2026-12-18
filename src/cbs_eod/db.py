"""Database connection and schema installation."""

import os
from importlib import resources

import psycopg

DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5432/cbs"


def connect(dsn: str | None = None) -> psycopg.Connection:
    """Connect using the given DSN, then CBS_DSN, then the local default."""
    conn = psycopg.connect(dsn or os.environ.get("CBS_DSN", DEFAULT_DSN))
    conn.execute("SET search_path TO cbs")
    conn.commit()
    return conn


def install_schema(conn: psycopg.Connection) -> None:
    """Drop and recreate the cbs schema. The caller commits."""
    conn.execute(resources.files("cbs_eod").joinpath("schema.sql").read_text("utf-8"))
