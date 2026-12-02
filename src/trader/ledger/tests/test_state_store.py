"""Ledger state store (schedule, portfolio lots) transactions and the single-instance lock.

Everything uses tmp_path files: no real state files, no network.
"""

from __future__ import annotations

import sqlite3

import pytest

from trader.ledger.lock import InstanceLock, InstanceLockError
from trader.ledger.write import Ledger


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "state.sqlite")


def test_fired_flag_is_never_unset_by_a_save(db):
    led = Ledger(db)
    game = {"game_id": "g", "home_team": "A", "away_team": "B", "tip_off_utc": "t",
            "trigger_time_utc": "t", "fired": False}
    led.replace_schedule({"date": "d", "games": {"g": dict(game)}})
    led.mark_game_fired("g")
    led.replace_schedule({"date": "d", "games": {"g": dict(game)}})   # stale in-memory copy
    assert led.get_schedule()["games"]["g"]["fired"] is True


# --- atomicity ---------------------------------------------------------------


def test_replace_portfolio_is_all_or_nothing(db):
    led = Ledger(db)
    led.replace_portfolio_lots({"A": [{"price": 1, "qty": 1, "time": 1.0}]})
    bad = {"B": [{"price": 2, "qty": 2, "time": 2.0}],
           "C": [{"price": None, "qty": 3, "time": 3.0}]}       # violates NOT NULL mid-way
    with pytest.raises(sqlite3.IntegrityError):
        led.replace_portfolio_lots(bad)
    assert led.load_portfolio_lots() == {"A": [{"price": 1, "qty": 1, "time": 1.0}]}


def test_replace_schedule_is_all_or_nothing(db):
    led = Ledger(db)
    led.replace_schedule({"date": "d1", "games": {"g1": {"fired": False}}})
    # g2 inserts fine, g3 fails to bind -> the DELETE and g2 must roll back too
    bad = {"date": "d2", "games": {"g2": {"fired": False}, "g3": {"home_team": {"not": "bindable"}}}}
    with pytest.raises(sqlite3.Error):
        led.replace_schedule(bad)
    assert led.get_schedule()["date"] == "d1"
    assert list(led.get_schedule()["games"]) == ["g1"]


# --- single-instance lock ----------------------------------------------------


def test_second_lock_attempt_is_refused_until_released(db):
    first = InstanceLock(db).acquire()
    with pytest.raises(InstanceLockError, match="already holds"):
        InstanceLock(db).acquire()
    first.release()
    second = InstanceLock(db).acquire()          # free again
    second.release()


def test_lock_context_manager_and_other_db_independent(tmp_path):
    a, b = str(tmp_path / "a.sqlite"), str(tmp_path / "b.sqlite")
    with InstanceLock(a):
        with InstanceLock(b):                    # different DB: no conflict
            pass
        with pytest.raises(InstanceLockError):
            InstanceLock(a).acquire()
    with InstanceLock(a):
        pass
