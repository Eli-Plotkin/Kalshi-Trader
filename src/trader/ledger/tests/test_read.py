"""trader.ledger.read: the error name readers catch."""

from __future__ import annotations

import sqlite3

import pytest

from trader.ledger.read import ReadError, connect_ro, read_table


def test_read_error_is_the_sqlite_error_so_callers_need_not_import_sqlite3():
    assert ReadError is sqlite3.Error


def test_reading_a_garbage_file_raises_read_error(tmp_path):
    p = tmp_path / "junk.db"
    p.write_bytes(b"not a database" * 50)
    with pytest.raises(ReadError):
        conn = connect_ro(str(p))
        try:
            read_table(conn, "decisions")
        finally:
            conn.close()
