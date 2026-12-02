"""Tests for trader.engine.settings: defaults, validation, immutability, and when .env is read."""

from __future__ import annotations

import dataclasses
import os

import pytest

from trader.engine import settings as settings_mod
from trader.engine.settings import BASE_URLS, Settings, load_settings

CREDS = {"API_KEY_ID": "key-id", "PRIVATE_KEY_PATH": "/keys/k.pem"}


def test_defaults_with_only_credentials():
    s = load_settings(dict(CREDS))
    assert s.KALSHI_ENV == "prod" and s.BASE_URL == BASE_URLS["prod"]
    assert (s.API_KEY_ID, s.PRIVATE_KEY_PATH) == ("key-id", "/keys/k.pem")
    assert (s.FAVORITE_PRICE_MIN, s.FAVORITE_PRICE_MAX) == (50, 99)
    assert s.BANKROLL_FRACTION == 0.05 and s.LIMIT_PRICE_BUFFER_CENTS == 1
    assert (s.MAX_DRAWDOWN_PCT, s.MAX_EXPOSURE_PCT) == (25.0, 30.0)
    assert s.SCHEDULE_FILE == "schedule_data.json"
    assert s.PORTFOLIO_FILE == "portfolio_data.json"
    assert s.HIGH_WATER_FILE == "high_water_mark.json"
    assert s.LEDGER_FILE == "data/nba_ledger.sqlite"
    assert (s.ALERT_NTFY_URL, s.ALERT_WEBHOOK_URL, s.HEALTHCHECK_URL) == ("", "", "")
    assert s.ALERT_MIN_LEVEL == "ERROR" and s.ALERT_COOLDOWN_MINUTES == 15.0
    assert (s.CONTROL_POLL_SECONDS, s.CONTROL_ALERT_AFTER_SECONDS) == (30.0, 300.0)
    assert s.CONTROL_FIRST_READ_TIMEOUT_SECONDS == 10.0
    assert s.ORDER_LOOKUP_DELAY_SECONDS == 3 and s.PRE_GAME_MAX_RETRIES == 3
    assert (s.CLOCK_SKEW_WARN_SECONDS, s.CLOCK_SKEW_MAX_LIVE_SECONDS) == (2.0, 30.0)


def test_kill_switch_defaults_to_the_repo_root():
    s = load_settings(dict(CREDS))
    root = os.path.abspath(os.path.join(os.path.dirname(settings_mod.__file__), "..", "..", ".."))
    assert s.KILL_SWITCH_FILE == os.path.join(root, "STOP_TRADING")
    assert os.path.isdir(os.path.join(root, "src", "trader"))


def test_every_variable_is_read():
    env = dict(CREDS, KALSHI_ENV="DEMO", STRATEGY_PRICE_MIN="70", STRATEGY_PRICE_MAX="90",
               STRATEGY_BANKROLL_FRACTION="0.1", STRATEGY_LIMIT_BUFFER_CENTS="2",
               STRATEGY_MAX_DRAWDOWN_PCT="10", STRATEGY_MAX_EXPOSURE_PCT="40",
               SCHEDULE_FILE="s.json", PORTFOLIO_FILE="p.json", HIGH_WATER_FILE="h.json",
               KILL_SWITCH_FILE="/tmp/STOP", LEDGER_FILE="/data/l.sqlite",
               ALERT_NTFY_URL="https://ntfy.example/t", ALERT_WEBHOOK_URL="https://hook.example/x",
               ALERT_MIN_LEVEL="WARNING", ALERT_COOLDOWN_MINUTES="5", HEALTHCHECK_URL="https://hc.example/u",
               CONTROL_POLL_SECONDS="12", CONTROL_ALERT_AFTER_SECONDS="60",
               CONTROL_FIRST_READ_TIMEOUT_SECONDS="4")
    s = load_settings(env)
    assert s.KALSHI_ENV == "demo" and s.BASE_URL == BASE_URLS["demo"]
    assert (s.FAVORITE_PRICE_MIN, s.FAVORITE_PRICE_MAX, s.LIMIT_PRICE_BUFFER_CENTS) == (70, 90, 2)
    assert (s.BANKROLL_FRACTION, s.MAX_DRAWDOWN_PCT, s.MAX_EXPOSURE_PCT) == (0.1, 10.0, 40.0)
    assert (s.SCHEDULE_FILE, s.PORTFOLIO_FILE, s.HIGH_WATER_FILE) == ("s.json", "p.json", "h.json")
    assert (s.KILL_SWITCH_FILE, s.LEDGER_FILE) == ("/tmp/STOP", "/data/l.sqlite")
    assert s.ALERT_NTFY_URL == "https://ntfy.example/t" and s.ALERT_WEBHOOK_URL == "https://hook.example/x"
    assert (s.ALERT_MIN_LEVEL, s.ALERT_COOLDOWN_MINUTES) == ("WARNING", 5.0)
    assert s.HEALTHCHECK_URL == "https://hc.example/u"
    assert (s.CONTROL_POLL_SECONDS, s.CONTROL_ALERT_AFTER_SECONDS) == (12.0, 60.0)
    assert s.CONTROL_FIRST_READ_TIMEOUT_SECONDS == 4.0
    assert isinstance(s.FAVORITE_PRICE_MIN, int) and isinstance(s.BANKROLL_FRACTION, float)


@pytest.mark.parametrize("missing", ["API_KEY_ID", "PRIVATE_KEY_PATH"])
def test_missing_credentials_raise(missing):
    env = dict(CREDS)
    env[missing] = ""
    with pytest.raises(ValueError, match="API Key or Key Path missing"):
        load_settings(env)
    del env[missing]
    with pytest.raises(ValueError, match="API Key or Key Path missing"):
        load_settings(env)


def test_tools_that_never_trade_can_load_without_credentials():
    s = load_settings({"KILL_SWITCH_FILE": "/tmp/STOP"}, require_credentials=False)
    assert (s.API_KEY_ID, s.PRIVATE_KEY_PATH) == ("", "")
    assert s.KILL_SWITCH_FILE == "/tmp/STOP" and s.ALERT_MIN_LEVEL == "ERROR"
    assert load_settings(dict(CREDS), require_credentials=False).API_KEY_ID == "key-id"
    with pytest.raises(ValueError, match="KALSHI_ENV must be one of"):
        load_settings({"KALSHI_ENV": "staging"}, require_credentials=False)


def test_unknown_kalshi_env_raises():
    with pytest.raises(ValueError, match="KALSHI_ENV must be one of"):
        load_settings(dict(CREDS, KALSHI_ENV="staging"))


def test_strategy_numbers_are_strict_but_empty_means_default():
    assert load_settings(dict(CREDS, STRATEGY_PRICE_MIN="", STRATEGY_BANKROLL_FRACTION="")).FAVORITE_PRICE_MIN == 50
    with pytest.raises(ValueError):
        load_settings(dict(CREDS, STRATEGY_PRICE_MIN="abc"))
    with pytest.raises(ValueError):
        load_settings(dict(CREDS, STRATEGY_PRICE_MAX="9.5"))          # int() rejects a decimal string
    with pytest.raises(ValueError):
        load_settings(dict(CREDS, STRATEGY_MAX_DRAWDOWN_PCT="lots"))


def test_alert_cooldown_and_first_read_timeout_fall_back_when_malformed():
    s = load_settings(dict(CREDS, ALERT_COOLDOWN_MINUTES="banana", CONTROL_FIRST_READ_TIMEOUT_SECONDS="x"))
    assert s.ALERT_COOLDOWN_MINUTES == 15.0 and s.CONTROL_FIRST_READ_TIMEOUT_SECONDS == 10.0
    s = load_settings(dict(CREDS, ALERT_COOLDOWN_MINUTES="", CONTROL_FIRST_READ_TIMEOUT_SECONDS=""))
    assert s.ALERT_COOLDOWN_MINUTES == 15.0 and s.CONTROL_FIRST_READ_TIMEOUT_SECONDS == 10.0


def test_control_poll_timing_is_strict():
    with pytest.raises(ValueError):
        load_settings(dict(CREDS, CONTROL_POLL_SECONDS="soon"))
    with pytest.raises(ValueError):
        load_settings(dict(CREDS, CONTROL_ALERT_AFTER_SECONDS=""))     # float("") raises, as before


def test_settings_are_immutable():
    s = load_settings(dict(CREDS))
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.LEDGER_FILE = "other.sqlite"
    assert dataclasses.replace(s, LEDGER_FILE="other.sqlite").LEDGER_FILE == "other.sqlite"
    assert isinstance(s, Settings)


def test_no_argument_loads_dotenv_then_reads_the_process_environment(monkeypatch):
    calls = []
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: calls.append(1))
    monkeypatch.setenv("API_KEY_ID", "env-key")
    monkeypatch.setenv("PRIVATE_KEY_PATH", "/env/k.pem")
    monkeypatch.setenv("LEDGER_FILE", "/env/ledger.sqlite")
    s = load_settings()
    assert calls == [1]
    assert (s.API_KEY_ID, s.LEDGER_FILE) == ("env-key", "/env/ledger.sqlite")


def test_a_mapping_is_read_without_touching_dotenv(monkeypatch):
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: pytest.fail("loaded .env"))
    assert load_settings(dict(CREDS)).API_KEY_ID == "key-id"
