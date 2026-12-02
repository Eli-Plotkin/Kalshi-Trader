"""The dashboard's settings: one typed, immutable object, read from the environment on demand.

`load_settings()` reads the process environment (after loading `.env` through dotenv, which never
overrides a variable that is already set) and returns a frozen `Settings`. Nothing is read at import
time (rules D1, D2): the app calls `load_settings()` once at the top of each run.

These are the values the dashboard used to take from the retired `nba_trading/config.py`, with the same
variables, defaults and validation:

- `LEDGER_FILE`: the local ledger (local mode), default `data/nba_ledger.sqlite`.
- `KILL_SWITCH_FILE`: the file the local kill-switch toggle creates and removes, default
  `STOP_TRADING` at the repo root, the same file the engine checks.
- `STRATEGY_MAX_DRAWDOWN_PCT`, `STRATEGY_MAX_EXPOSURE_PCT`: shown next to the local metrics.
  Unset or empty means the default; anything else must parse as a number (ValueError).

The remote-mode variables (`DASHBOARD_*`, `REPLICATION_*`, `CONTROL_*`) are read by `remote`,
`auth` and `stores`, each inside a function.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    LEDGER_FILE: str
    KILL_SWITCH_FILE: str
    MAX_DRAWDOWN_PCT: float
    MAX_EXPOSURE_PCT: float


def _repo_root() -> str:
    """The checkout (or image) root: src/trader/dashboard/ is three levels below it."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, os.pardir, os.pardir, os.pardir))


def _strict_float(env: Mapping[str, str], name: str, default: float) -> float:
    """The STRATEGY_* rule: unset or empty means the default; anything else must parse."""
    raw = env.get(name)
    return float(raw) if raw not in (None, "") else default


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Read and validate the dashboard's settings. With no argument, loads `.env` and reads
    `os.environ`; pass a mapping to read that instead (tests). Raises ValueError on a bad number."""
    if environ is None:
        load_dotenv()
        environ = os.environ
    env = environ
    return Settings(
        LEDGER_FILE=env.get("LEDGER_FILE", "data/nba_ledger.sqlite"),
        KILL_SWITCH_FILE=env.get("KILL_SWITCH_FILE", os.path.join(_repo_root(), "STOP_TRADING")),
        MAX_DRAWDOWN_PCT=_strict_float(env, "STRATEGY_MAX_DRAWDOWN_PCT", 25.0),
        MAX_EXPOSURE_PCT=_strict_float(env, "STRATEGY_MAX_EXPOSURE_PCT", 30.0),
    )
