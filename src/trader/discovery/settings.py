"""Discovery's settings: one typed, immutable object, read from the environment on demand.

`load_settings()` reads the process environment (after loading `.env` through dotenv, which never
overrides a variable that is already set) and returns a frozen `Settings`. Nothing is read at import
time (rules D1, D2): each script calls `load_settings()` once, when it parses its command line.

These are the values the research scripts used to take from the retired `strategy_config.py` and
`os.getenv`, with the same variables, defaults and validation:

- `STRATEGY_PRICE_MIN`, `STRATEGY_PRICE_MAX`: the default price band in cents (50 and 99).
  Unset or empty means the default; anything else must parse as an integer (ValueError).
- `STRATEGY_SPORT`: the default sport for the simulators, `NBA` when unset.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    PRICE_MIN: int
    PRICE_MAX: int
    SPORT: str


def _strict_int(env: Mapping[str, str], name: str, default: int) -> int:
    """The STRATEGY_* rule: unset or empty means the default; anything else must parse."""
    raw = env.get(name)
    return int(raw) if raw not in (None, "") else default


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Read and validate discovery's settings. With no argument, loads `.env` and reads
    `os.environ`; pass a mapping to read that instead (tests). Raises ValueError on a bad number."""
    if environ is None:
        load_dotenv()
        environ = os.environ
    env = environ
    return Settings(
        PRICE_MIN=_strict_int(env, "STRATEGY_PRICE_MIN", 50),
        PRICE_MAX=_strict_int(env, "STRATEGY_PRICE_MAX", 99),
        SPORT=env.get("STRATEGY_SPORT", "NBA"),
    )
