"""Dashboard data layer: the parts that need no ledger written by the engine.

The tests that read a seeded ledger build it with trader.ledger.write, which the dashboard may not
import (rule A7); they are in tests/integration/test_dashboard.py."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from trader.dashboard import data
from trader.ledger.read import connect_ro


def test_breakeven_win_rate():
    assert data.breakeven_win_rate(93.0) == pytest.approx(0.93 + 0.07 * 0.93 * 0.07)
    assert data.breakeven_win_rate(50.0) == pytest.approx(0.5175)


def test_set_kill_switch_creates_and_removes_file(tmp_path):
    f = tmp_path / "STOP_TRADING"
    data.set_kill_switch(str(f), True)
    assert f.exists()
    data.set_kill_switch(str(f), False)
    assert not f.exists()
    data.set_kill_switch(str(f), False)                       # removing twice is fine


def test_dashboard_body_is_a_10s_fragment():
    src = (Path(data.__file__).with_name("app.py")).read_text()
    assert "@st.fragment(run_every=REFRESH_SECONDS)" in src and "REFRESH_SECONDS = 10" in src


def test_connect_ro_on_a_garbage_file_raises_a_sqlite_error_the_app_handles(tmp_path):
    p = tmp_path / "junk.sqlite"
    p.write_bytes(b"not a database" * 50)
    import pandas as pd
    with pytest.raises((sqlite3.Error, pd.errors.DatabaseError)):     # pandas wraps sqlite errors
        data.load_frames(connect_ro(str(p)))
