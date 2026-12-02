"""Tests for trader.discovery.settings: defaults, validation, immutability, and when .env is read."""

from __future__ import annotations

import dataclasses

import pytest

from trader.discovery import settings as settings_mod
from trader.discovery.settings import load_settings


def test_defaults():
    s = load_settings({})
    assert (s.PRICE_MIN, s.PRICE_MAX, s.SPORT) == (50, 99, "NBA")


def test_every_variable_is_read():
    s = load_settings({"STRATEGY_PRICE_MIN": "70", "STRATEGY_PRICE_MAX": "95",
                       "STRATEGY_SPORT": "NHL"})
    assert (s.PRICE_MIN, s.PRICE_MAX, s.SPORT) == (70, 95, "NHL")
    assert type(s.PRICE_MIN) is int and type(s.PRICE_MAX) is int


def test_band_is_strict_but_empty_means_default():
    assert load_settings({"STRATEGY_PRICE_MIN": "", "STRATEGY_PRICE_MAX": ""}).PRICE_MIN == 50
    with pytest.raises(ValueError):
        load_settings({"STRATEGY_PRICE_MIN": "cheap"})
    with pytest.raises(ValueError):
        load_settings({"STRATEGY_PRICE_MAX": "9.5"})


def test_sport_is_taken_as_given():
    # os.getenv("STRATEGY_SPORT", "NBA") semantics: only an unset variable means the default.
    assert load_settings({"STRATEGY_SPORT": ""}).SPORT == ""


def test_settings_are_immutable():
    s = load_settings({})
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.PRICE_MIN = 1


def test_no_argument_loads_dotenv_then_reads_the_process_environment(monkeypatch):
    calls = []
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: calls.append(1))
    monkeypatch.setenv("STRATEGY_PRICE_MAX", "88")
    assert load_settings().PRICE_MAX == 88
    assert calls == [1]


def test_a_mapping_is_read_without_touching_dotenv(monkeypatch):
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: pytest.fail("loaded .env"))
    assert load_settings({"STRATEGY_SPORT": "MLB"}).SPORT == "MLB"
