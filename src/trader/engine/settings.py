"""The engine's settings: one typed, immutable object, read from the environment on demand.

`load_settings()` reads the process environment (after loading `.env` through dotenv, which never
overrides a variable that is already set) and returns a frozen `Settings`. Nothing is read at import
time (rules D1, D2): the engine calls `load_settings()` once at startup and passes the object, or
pieces of it, down.

It covers everything the old config modules read, with the same names, defaults and validation
(those modules were deleted in the restructure; `tests/test_settings_retired_values.py` pins
their values):

- `kalshi/config.py`: `KALSHI_ENV` (prod or demo), `BASE_URL`, `API_KEY_ID`, `PRIVATE_KEY_PATH`.
  Missing credentials or an unknown `KALSHI_ENV` raise `ValueError`, as before.
- `strategy_config.py`: the `STRATEGY_*` variables. The attributes carry the names
  `nba_trading/config.py` re-exported them under (`FAVORITE_PRICE_MIN` is `STRATEGY_PRICE_MIN`,
  `LIMIT_PRICE_BUFFER_CENTS` is `STRATEGY_LIMIT_BUFFER_CENTS`, ...). A malformed number raises.
- `nba_trading/config.py`: file paths, alerting, remote-pause timing, and the fixed scheduling
  constants (not read from the environment; kept here so the engine has one settings object).

The attribute names are the old module attributes, upper case, so code that read `config.X` reads
`settings.X`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from dotenv import load_dotenv

BASE_URLS = {
    "prod": "https://api.elections.kalshi.com/trade-api/v2",
    "demo": "https://demo-api.kalshi.co/trade-api/v2",
}


@dataclass(frozen=True)
class Settings:
    # --- Kalshi (from the retired kalshi/config.py) ---
    KALSHI_ENV: str
    BASE_URL: str
    API_KEY_ID: str
    PRIVATE_KEY_PATH: str

    # --- Strategy (from the retired strategy_config.py, under nba_trading/config.py's names) ---
    FAVORITE_PRICE_MIN: int
    FAVORITE_PRICE_MAX: int
    BANKROLL_FRACTION: float
    LIMIT_PRICE_BUFFER_CENTS: int
    MAX_DRAWDOWN_PCT: float
    MAX_EXPOSURE_PCT: float

    # --- Files (from the retired nba_trading/config.py) ---
    SCHEDULE_FILE: str
    PORTFOLIO_FILE: str
    HIGH_WATER_FILE: str
    KILL_SWITCH_FILE: str
    LEDGER_FILE: str

    # --- Alerting / dead-man's switch. Empty = disabled ---
    ALERT_NTFY_URL: str
    ALERT_WEBHOOK_URL: str
    ALERT_MIN_LEVEL: str
    ALERT_COOLDOWN_MINUTES: float
    HEALTHCHECK_URL: str

    # --- Remote pause ---
    CONTROL_POLL_SECONDS: float
    CONTROL_ALERT_AFTER_SECONDS: float
    CONTROL_FIRST_READ_TIMEOUT_SECONDS: float

    # --- Fixed constants (not read from the environment; kept here so the engine has one settings object) ---
    PRE_GAME_MISFIRE_GRACE_SECONDS: int = 300
    CONFIRM_FILL_MISFIRE_GRACE_SECONDS: int = 3600
    HEALTH_MISFIRE_GRACE_SECONDS: int = 300
    PRE_GAME_MAX_RETRIES: int = 3
    PRE_GAME_RETRY_DELAY_SECONDS: int = 60
    PRE_GAME_RETRY_STOP_BEFORE_TIP_SECONDS: int = 180
    TRADE_LOCK_TIMEOUT_SECONDS: int = 90
    ORDER_LOOKUP_DELAY_SECONDS: int = 3
    SCHEDULE_RETRY_MISFIRE_GRACE_SECONDS: int = 600
    CLOCK_SKEW_WARN_SECONDS: float = 2.0
    CLOCK_SKEW_MAX_LIVE_SECONDS: float = 30.0
    LIVENESS_INTERVAL_SECONDS: int = 60
    LIVENESS_MISFIRE_GRACE_SECONDS: int = 120


def _repo_root() -> str:
    """The checkout (or image) root: src/trader/engine/ is three levels below it."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(here, os.pardir, os.pardir, os.pardir))


def _strict_int(env: Mapping[str, str], name: str, default: int) -> int:
    """The STRATEGY_* rule: unset or empty means the default; anything else must parse."""
    raw = env.get(name)
    return int(raw) if raw not in (None, "") else default


def _strict_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    return float(raw) if raw not in (None, "") else default


def _lenient_float(env: Mapping[str, str], name: str, default: float) -> float:
    """The lenient rule: a malformed value falls back to the default."""
    try:
        return float(env.get(name, "") or default)
    except ValueError:
        return float(default)


def load_settings(environ: Mapping[str, str] | None = None, *,
                  require_credentials: bool = True) -> Settings:
    """Read and validate every setting. With no argument, loads `.env` and reads `os.environ`;
    pass a mapping to read that instead (tests). Raises ValueError on an invalid value.

    `require_credentials=False` is for the command-line tools that never talk to Kalshi (the
    replication publisher, the admin pause commands): missing Kalshi credentials are then left
    empty instead of raising, since those tools never needed them."""
    if environ is None:
        load_dotenv()
        environ = os.environ
    env = environ

    kalshi_env = env.get("KALSHI_ENV", "prod").lower()
    if kalshi_env not in BASE_URLS:
        raise ValueError(f"KALSHI_ENV must be one of {sorted(BASE_URLS)}, got {kalshi_env!r}")
    api_key_id = env.get("API_KEY_ID")
    private_key_path = env.get("PRIVATE_KEY_PATH")
    if require_credentials and (not api_key_id or not private_key_path):
        raise ValueError("CRITICAL ERROR: API Key or Key Path missing from .env file.")

    return Settings(
        KALSHI_ENV=kalshi_env,
        BASE_URL=BASE_URLS[kalshi_env],
        API_KEY_ID=api_key_id or "",
        PRIVATE_KEY_PATH=private_key_path or "",
        FAVORITE_PRICE_MIN=_strict_int(env, "STRATEGY_PRICE_MIN", 50),
        FAVORITE_PRICE_MAX=_strict_int(env, "STRATEGY_PRICE_MAX", 99),
        BANKROLL_FRACTION=_strict_float(env, "STRATEGY_BANKROLL_FRACTION", 0.05),
        LIMIT_PRICE_BUFFER_CENTS=_strict_int(env, "STRATEGY_LIMIT_BUFFER_CENTS", 1),
        MAX_DRAWDOWN_PCT=_strict_float(env, "STRATEGY_MAX_DRAWDOWN_PCT", 25.0),
        MAX_EXPOSURE_PCT=_strict_float(env, "STRATEGY_MAX_EXPOSURE_PCT", 30.0),
        SCHEDULE_FILE=env.get("SCHEDULE_FILE", "schedule_data.json"),
        PORTFOLIO_FILE=env.get("PORTFOLIO_FILE", "portfolio_data.json"),
        HIGH_WATER_FILE=env.get("HIGH_WATER_FILE", "high_water_mark.json"),
        KILL_SWITCH_FILE=env.get("KILL_SWITCH_FILE", os.path.join(_repo_root(), "STOP_TRADING")),
        LEDGER_FILE=env.get("LEDGER_FILE", "data/nba_ledger.sqlite"),
        ALERT_NTFY_URL=env.get("ALERT_NTFY_URL", ""),
        ALERT_WEBHOOK_URL=env.get("ALERT_WEBHOOK_URL", ""),
        ALERT_MIN_LEVEL=env.get("ALERT_MIN_LEVEL", "ERROR"),
        ALERT_COOLDOWN_MINUTES=_lenient_float(env, "ALERT_COOLDOWN_MINUTES", 15),
        HEALTHCHECK_URL=env.get("HEALTHCHECK_URL", ""),
        CONTROL_POLL_SECONDS=float(env.get("CONTROL_POLL_SECONDS", "30")),
        CONTROL_ALERT_AFTER_SECONDS=float(env.get("CONTROL_ALERT_AFTER_SECONDS", "300")),
        CONTROL_FIRST_READ_TIMEOUT_SECONDS=_lenient_float(env, "CONTROL_FIRST_READ_TIMEOUT_SECONDS", 10),
    )
