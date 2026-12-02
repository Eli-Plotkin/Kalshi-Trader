"""Shared test setup for the trader.engine tests."""

import pytest

from trader.engine.tests.fakes import make_settings


@pytest.fixture(autouse=True)
def _bot_settings(monkeypatch, tmp_path):
    """Every test sees the bot's default settings, as the bot has them after startup, with two
    exceptions.

    The ledger path is in the test's own tmp dir: tests that start the run loop write the liveness
    beacon (bot_alive.json) next to the ledger, and must never touch the REAL ledger's data/ dir.

    The bot pauses a few seconds before looking up an order whose POST timed out. That is real
    behaviour in production but would add seconds to every timeout test; tests that care about the
    pause set it explicitly (see test_review_fixes.py::test_F4_the_first_lookup_waits...)."""
    from trader.engine import state
    monkeypatch.setattr(state, "SETTINGS", make_settings(ORDER_LOOKUP_DELAY_SECONDS=0,
                                                         LEDGER_FILE=str(tmp_path / "nba_ledger.sqlite")))
