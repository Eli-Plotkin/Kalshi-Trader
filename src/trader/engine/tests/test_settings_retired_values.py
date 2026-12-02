"""trader.engine.settings gives exactly what the retired config modules gave.

The bot used to read its settings from `nba_trading/config.py`, `kalshi/config.py` and
`strategy_config.py`. Those modules were deleted; the tables below are their values, recorded from
the modules themselves for the same two environments (only credentials; every variable set), so
the new loader stays held to them in value and in exact type.
"""

from __future__ import annotations

import dataclasses
import os

from trader.engine import settings as settings_mod
from trader.engine.settings import load_settings

CREDS = {"API_KEY_ID": "key-id", "PRIVATE_KEY_PATH": "/keys/k_file"}

EVERY_VARIABLE = dict(
    CREDS, KALSHI_ENV="DEMO", STRATEGY_PRICE_MIN="50", STRATEGY_PRICE_MAX="60",
    STRATEGY_BANKROLL_FRACTION="0.1", STRATEGY_LIMIT_BUFFER_CENTS="2",
    STRATEGY_MAX_DRAWDOWN_PCT="10", STRATEGY_MAX_EXPOSURE_PCT="40",
    SCHEDULE_FILE="s.json", PORTFOLIO_FILE="p.json", HIGH_WATER_FILE="h.json",
    KILL_SWITCH_FILE="/tmp/STOP", LEDGER_FILE="/d/l.db",
    ALERT_NTFY_URL="https://ntfy.example/t", ALERT_WEBHOOK_URL="https://hook.example/x",
    ALERT_MIN_LEVEL="WARNING", ALERT_COOLDOWN_MINUTES="5", HEALTHCHECK_URL="https://hc.example/u",
    CONTROL_POLL_SECONDS="12", CONTROL_ALERT_AFTER_SECONDS="60",
    CONTROL_FIRST_READ_TIMEOUT_SECONDS="4",
)

# Fixed constants of the old nba_trading/config.py (never read from the environment).
FIXED = {
    "PRE_GAME_MISFIRE_GRACE_SECONDS": 300, "CONFIRM_FILL_MISFIRE_GRACE_SECONDS": 3600,
    "HEALTH_MISFIRE_GRACE_SECONDS": 300, "PRE_GAME_MAX_RETRIES": 3,
    "PRE_GAME_RETRY_DELAY_SECONDS": 60, "PRE_GAME_RETRY_STOP_BEFORE_TIP_SECONDS": 180,
    "TRADE_LOCK_TIMEOUT_SECONDS": 90, "ORDER_LOOKUP_DELAY_SECONDS": 3,
    "SCHEDULE_RETRY_MISFIRE_GRACE_SECONDS": 600, "CLOCK_SKEW_WARN_SECONDS": 2.0,
    "CLOCK_SKEW_MAX_LIVE_SECONDS": 30.0, "LIVENESS_INTERVAL_SECONDS": 60,
    "LIVENESS_MISFIRE_GRACE_SECONDS": 120,
}

PROD_URL = "https://api.elections.kalshi.com/trade-api/v2"
DEMO_URL = "https://demo-api.kalshi.co/trade-api/v2"


def _repo_kill_switch():
    root = os.path.abspath(os.path.join(os.path.dirname(settings_mod.__file__), "..", "..", ".."))
    return os.path.join(root, "STOP_TRADING")


def _retired_defaults():
    return dict(
        FIXED, KALSHI_ENV="prod", BASE_URL=PROD_URL, API_KEY_ID="key-id", PRIVATE_KEY_PATH="/keys/k_file",
        BANKROLL_FRACTION=0.05, LIMIT_PRICE_BUFFER_CENTS=1, FAVORITE_PRICE_MIN=50, FAVORITE_PRICE_MAX=99,
        MAX_DRAWDOWN_PCT=25.0, MAX_EXPOSURE_PCT=30.0,
        SCHEDULE_FILE="schedule_data.json", PORTFOLIO_FILE="portfolio_data.json",
        HIGH_WATER_FILE="high_water_mark.json", KILL_SWITCH_FILE=_repo_kill_switch(),
        LEDGER_FILE="data/nba_ledger.sqlite", ALERT_NTFY_URL="", ALERT_WEBHOOK_URL="",
        ALERT_MIN_LEVEL="ERROR", ALERT_COOLDOWN_MINUTES=15.0, HEALTHCHECK_URL="",
        CONTROL_POLL_SECONDS=30.0, CONTROL_ALERT_AFTER_SECONDS=300.0,
        CONTROL_FIRST_READ_TIMEOUT_SECONDS=10.0,
    )


RETIRED_EVERY_VARIABLE = dict(
    FIXED, KALSHI_ENV="demo", BASE_URL=DEMO_URL, API_KEY_ID="key-id", PRIVATE_KEY_PATH="/keys/k_file",
    BANKROLL_FRACTION=0.1, LIMIT_PRICE_BUFFER_CENTS=2, FAVORITE_PRICE_MIN=50, FAVORITE_PRICE_MAX=60,
    MAX_DRAWDOWN_PCT=10.0, MAX_EXPOSURE_PCT=40.0,
    SCHEDULE_FILE="s.json", PORTFOLIO_FILE="p.json", HIGH_WATER_FILE="h.json",
    KILL_SWITCH_FILE="/tmp/STOP", LEDGER_FILE="/d/l.db",
    ALERT_NTFY_URL="https://ntfy.example/t", ALERT_WEBHOOK_URL="https://hook.example/x",
    ALERT_MIN_LEVEL="WARNING", ALERT_COOLDOWN_MINUTES=5.0, HEALTHCHECK_URL="https://hc.example/u",
    CONTROL_POLL_SECONDS=12.0, CONTROL_ALERT_AFTER_SECONDS=60.0, CONTROL_FIRST_READ_TIMEOUT_SECONDS=4.0,
)


def _assert_same(settings, expected):
    got = dataclasses.asdict(settings)
    assert set(got) == set(expected)
    for name, value in expected.items():
        assert got[name] == value, name
        assert type(got[name]) is type(value), name


def test_defaults_are_the_retired_config_values():
    _assert_same(load_settings(dict(CREDS)), _retired_defaults())


def test_every_variable_set_gives_the_retired_config_values():
    _assert_same(load_settings(dict(EVERY_VARIABLE)), RETIRED_EVERY_VARIABLE)


def test_fields_are_exactly_the_retired_public_settings():
    fields = {f.name for f in dataclasses.fields(load_settings(dict(CREDS)))}
    assert fields == set(RETIRED_EVERY_VARIABLE)
    assert len(fields) == 36
