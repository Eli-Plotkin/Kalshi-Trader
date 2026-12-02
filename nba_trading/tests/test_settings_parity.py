"""The new settings loaders (trader.engine.settings, trader.dashboard.settings, trader.discovery.settings)
give the same values as the old config modules.

Lives on the old side because only old code may import both. Goes away with the old config modules.
"""

from __future__ import annotations

import dataclasses
import os

import strategy_config
from kalshi import config as kalshi_config
from nba_trading import config
from trader.engine.settings import load_settings

# conftest.py patches this one to 0 on the old module for every test.
PATCHED_BY_CONFTEST = {"ORDER_LOOKUP_DELAY_SECONDS"}


def test_new_loader_matches_the_old_modules_on_this_environment():
    s = load_settings(dict(os.environ))     # the old modules already loaded .env into os.environ
    kalshi_names = {"KALSHI_ENV", "BASE_URL", "API_KEY_ID", "PRIVATE_KEY_PATH"}
    for field in dataclasses.fields(s):
        name = field.name
        if name in PATCHED_BY_CONFTEST:
            continue
        old = getattr(kalshi_config if name in kalshi_names else config, name)
        assert getattr(s, name) == old, name
        assert type(getattr(s, name)) is type(old), name
    assert s.FAVORITE_PRICE_MIN == strategy_config.PRICE_MIN
    assert s.FAVORITE_PRICE_MAX == strategy_config.PRICE_MAX
    assert s.LIMIT_PRICE_BUFFER_CENTS == strategy_config.LIMIT_BUFFER_CENTS


def test_every_public_old_setting_has_a_field():
    fields = {f.name for f in dataclasses.fields(load_settings(dict(os.environ)))}
    old = {n for n in vars(config) if n.isupper() and not n.startswith("_")}
    old |= {n for n in vars(kalshi_config) if n.isupper() and n != "BASE_URLS"}
    assert old <= fields, sorted(old - fields)


def test_dashboard_loader_matches_what_the_dashboard_read_from_config():
    from trader.dashboard.settings import load_settings as load_dashboard_settings
    s = load_dashboard_settings(dict(os.environ))
    for name in ("LEDGER_FILE", "KILL_SWITCH_FILE", "MAX_DRAWDOWN_PCT", "MAX_EXPOSURE_PCT"):
        assert getattr(s, name) == getattr(config, name), name
        assert type(getattr(s, name)) is type(getattr(config, name)), name


def test_discovery_loader_matches_what_the_research_scripts_read():
    from trader.discovery.settings import load_settings as load_discovery_settings
    s = load_discovery_settings(dict(os.environ))
    assert (s.PRICE_MIN, s.PRICE_MAX) == (strategy_config.PRICE_MIN, strategy_config.PRICE_MAX)
    assert type(s.PRICE_MIN) is int and type(s.PRICE_MAX) is int
    assert s.SPORT == os.getenv("STRATEGY_SPORT", "NBA")
