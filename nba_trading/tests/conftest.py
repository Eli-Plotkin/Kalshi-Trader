"""Shared test setup for nba_trading."""

import pytest

from nba_trading.tests.fakes import make_settings


@pytest.fixture(autouse=True)
def _bot_settings(monkeypatch):
    """Every test sees the bot's default settings, as the bot has them after startup.

    One exception: the bot pauses a few seconds before looking up an order whose POST timed out.
    That is real behaviour in production but would add seconds to every timeout test; tests that
    care about the pause set it explicitly (see test_review_fixes.py::test_F4_the_first_lookup_waits...)."""
    from nba_trading import state
    monkeypatch.setattr(state, "SETTINGS", make_settings(ORDER_LOOKUP_DELAY_SECONDS=0))


@pytest.fixture(autouse=True)
def _isolate_liveness_beacon(monkeypatch, tmp_path):
    """Tests that start the run loop would otherwise write bot_alive.json next to the REAL ledger in
    data/. Point the beacon at the test's own tmp dir (consistently for the writer and the publisher)."""
    from trader.engine import liveness
    monkeypatch.setattr(liveness, "alive_path", lambda ledger_path: str(tmp_path / "bot_alive.json"))
