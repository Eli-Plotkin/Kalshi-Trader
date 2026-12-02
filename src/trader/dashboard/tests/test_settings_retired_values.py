"""trader.dashboard.settings gives exactly what the dashboard used to read from the retired
`nba_trading/config.py` (which took the two limits from `strategy_config.py`).

The values below were recorded from those modules for the same environments.
"""

from __future__ import annotations

import os

from trader.dashboard import settings as settings_mod
from trader.dashboard.settings import load_settings


def _repo_kill_switch():
    root = os.path.abspath(os.path.join(os.path.dirname(settings_mod.__file__), "..", "..", ".."))
    return os.path.join(root, "STOP_TRADING")


def test_values_are_what_the_dashboard_read_from_the_retired_config():
    cases = [
        ({}, {"LEDGER_FILE": "data/nba_ledger.sqlite", "KILL_SWITCH_FILE": _repo_kill_switch(),
              "MAX_DRAWDOWN_PCT": 25.0, "MAX_EXPOSURE_PCT": 30.0}),
        ({"LEDGER_FILE": "/d/l.db", "KILL_SWITCH_FILE": "/tmp/STOP",
          "STRATEGY_MAX_DRAWDOWN_PCT": "10", "STRATEGY_MAX_EXPOSURE_PCT": "40"},
         {"LEDGER_FILE": "/d/l.db", "KILL_SWITCH_FILE": "/tmp/STOP",
          "MAX_DRAWDOWN_PCT": 10.0, "MAX_EXPOSURE_PCT": 40.0}),
    ]
    for env, expected in cases:
        s = load_settings(env)
        for name, value in expected.items():
            assert getattr(s, name) == value, (env, name)
            assert type(getattr(s, name)) is type(value), (env, name)
