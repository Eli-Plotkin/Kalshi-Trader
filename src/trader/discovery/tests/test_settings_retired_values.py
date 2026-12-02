"""trader.discovery.settings gives exactly what the research scripts used to read: the band from
the retired `strategy_config.py`, the sport from `os.getenv("STRATEGY_SPORT", "NBA")`.

The values below were recorded from `strategy_config` for the same environments.
"""

from __future__ import annotations

from trader.discovery.settings import load_settings


def test_values_are_the_retired_strategy_config_band_and_sport():
    cases = [
        ({}, (50, 99, "NBA")),
        ({"STRATEGY_PRICE_MIN": "", "STRATEGY_PRICE_MAX": ""}, (50, 99, "NBA")),
        ({"STRATEGY_PRICE_MIN": "70", "STRATEGY_PRICE_MAX": "90", "STRATEGY_SPORT": "NHL"}, (70, 90, "NHL")),
    ]
    for env, expected in cases:
        s = load_settings(env)
        assert (s.PRICE_MIN, s.PRICE_MAX, s.SPORT) == expected, env
        assert type(s.PRICE_MIN) is int and type(s.PRICE_MAX) is int, env
