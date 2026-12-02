"""Tests for trader.dashboard.settings: defaults, validation, immutability, and when .env is read."""

from __future__ import annotations

import dataclasses
import os

import pytest

from trader.dashboard import settings as settings_mod
from trader.dashboard.settings import load_settings


def test_defaults():
    s = load_settings({})
    assert s.LEDGER_FILE == "data/nba_ledger.sqlite"
    assert (s.MAX_DRAWDOWN_PCT, s.MAX_EXPOSURE_PCT) == (25.0, 30.0)


def test_kill_switch_defaults_to_the_repo_root():
    s = load_settings({})
    root = os.path.abspath(os.path.join(os.path.dirname(settings_mod.__file__), "..", "..", ".."))
    assert s.KILL_SWITCH_FILE == os.path.join(root, "STOP_TRADING")
    assert os.path.isdir(os.path.join(root, "src", "trader"))


def test_every_variable_is_read():
    s = load_settings({"LEDGER_FILE": "/d/l.db", "KILL_SWITCH_FILE": "/d/STOP",
                       "STRATEGY_MAX_DRAWDOWN_PCT": "10", "STRATEGY_MAX_EXPOSURE_PCT": "40"})
    assert (s.LEDGER_FILE, s.KILL_SWITCH_FILE) == ("/d/l.db", "/d/STOP")
    assert (s.MAX_DRAWDOWN_PCT, s.MAX_EXPOSURE_PCT) == (10.0, 40.0)
    assert type(s.MAX_DRAWDOWN_PCT) is float and type(s.MAX_EXPOSURE_PCT) is float


def test_limits_are_strict_but_empty_means_default():
    assert load_settings({"STRATEGY_MAX_DRAWDOWN_PCT": ""}).MAX_DRAWDOWN_PCT == 25.0
    with pytest.raises(ValueError):
        load_settings({"STRATEGY_MAX_DRAWDOWN_PCT": "lots"})
    with pytest.raises(ValueError):
        load_settings({"STRATEGY_MAX_EXPOSURE_PCT": "lots"})


def test_settings_are_immutable():
    s = load_settings({})
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.LEDGER_FILE = "other"


def test_no_argument_loads_dotenv_then_reads_the_process_environment(monkeypatch):
    calls = []
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: calls.append(1))
    monkeypatch.setenv("LEDGER_FILE", "/from/env.db")
    assert load_settings().LEDGER_FILE == "/from/env.db"
    assert calls == [1]


def test_a_mapping_is_read_without_touching_dotenv(monkeypatch):
    monkeypatch.setattr(settings_mod, "load_dotenv", lambda *a, **k: pytest.fail("loaded .env"))
    assert load_settings({"LEDGER_FILE": "x"}).LEDGER_FILE == "x"
