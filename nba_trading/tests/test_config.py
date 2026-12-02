"""nba_trading/config.py, which only the dashboard still reads."""

from nba_trading import config


def test_malformed_cooldown_env_does_not_crash_config(monkeypatch):
    monkeypatch.setenv("ALERT_COOLDOWN_MINUTES", "banana")
    assert config._float_env("ALERT_COOLDOWN_MINUTES", 15) == 15.0
