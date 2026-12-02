"""The research scripts take their default band and sport from the discovery settings, read when
the command line is parsed (not at import)."""

from __future__ import annotations

import pytest

from misprice_discovery import analyze_multisport
from misprice_discovery import edge_validation
from misprice_discovery import friction_simulator
from misprice_discovery import kelly_simulator
from misprice_discovery import walk_forward_validation

SCRIPTS = [analyze_multisport, edge_validation, friction_simulator, kelly_simulator,
           walk_forward_validation]
WITH_SPORT = [friction_simulator, kelly_simulator, walk_forward_validation]


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda m: m.__name__)
def test_default_band_is_read_when_the_command_line_is_parsed(script, monkeypatch):
    monkeypatch.setenv("STRATEGY_PRICE_MIN", "61")
    monkeypatch.setenv("STRATEGY_PRICE_MAX", "88")
    args = script._parse_args([])
    assert (args.low, args.high) == (61, 88)


@pytest.mark.parametrize("script", WITH_SPORT, ids=lambda m: m.__name__)
def test_default_sport_is_read_when_the_command_line_is_parsed(script, monkeypatch):
    monkeypatch.setenv("STRATEGY_SPORT", "NHL")
    assert script._parse_args([]).sport == "NHL"


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda m: m.__name__)
def test_flags_override_the_settings(script, monkeypatch):
    monkeypatch.setenv("STRATEGY_PRICE_MIN", "61")
    args = script._parse_args(["--low", "70", "--high", "80"])
    assert (args.low, args.high) == (70, 80)


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda m: m.__name__)
def test_a_bad_band_stops_the_script(script, monkeypatch):
    monkeypatch.setenv("STRATEGY_PRICE_MIN", "cheap")
    with pytest.raises(ValueError):
        script._parse_args([])
