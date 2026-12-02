"""Queries over the ledger. Safe for the dashboard: read-only connections, no writes."""
from __future__ import annotations

import sqlite3

# What a failed read raises (a corrupt or half-synced copy, a missing table). Callers catch this
# name, so only the ledger imports sqlite3 (rule B8).
ReadError = sqlite3.Error


def connect_ro(path):
    """Open the ledger read-only (SQLite URI mode=ro).

    The synced copy comes from a bucket, so it is untrusted input: `trusted_schema=OFF` stops a
    crafted schema (views, triggers, generated columns, CHECK/DEFAULT expressions) from calling
    application-defined or unsafe SQL functions while we read, and extension loading is disabled.
    """
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        if hasattr(conn, "enable_load_extension"):
            conn.enable_load_extension(False)
    except Exception:
        conn.close()
        raise
    return conn


def read_table(conn, table):
    """Every row of a ledger table: (column names, rows as tuples)."""
    cur = conn.execute(f"SELECT * FROM {table}")
    return [d[0] for d in cur.description], cur.fetchall()
