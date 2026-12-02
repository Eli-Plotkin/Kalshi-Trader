"""The ledger schema and its migrations: shared by the writer, the readers and replication.

SQLite trade ledger for the NBA bot: the source of truth for the dashboard.

Every decision the bot makes (buy OR skip, with the reason) is recorded, plus
orders, fills, settlements, equity snapshots, and health events. The bot is
the only writer; the dashboard opens the file read-only.

Tables:
  decisions    one row per game evaluation: what the bot saw and chose
  orders       one row per order attempt (outcome, fill count once known); lifecycle in
               docs/design-g4-reconciliation.md section 3
  settlements  realized PnL once the market resolves (source: computed | kalshi_fills | ...)
  kalshi_fills Kalshi's own fill records (actual price + fee), synced by the bot
  paper_trades one-contract hypothetical trades for in-band DRY-RUN decisions, settled
               against the real market result (measures edge with no money at risk)
  snapshots    equity / drawdown over time
  events       heartbeats and anything an operator should see (errors, alerts)

Durable bot state lives here too, so ONE file (replicated by Litestream) is all
that needs backing up:
  portfolio_lots  open tax lots per ticker (what Portfolio tracks)
  schedule_games  today's games + their 'fired' flags (the schedule date is in kv)
  kv              small key/value state: high-water peak, schedule date, import markers
"""
from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    game_id TEXT NOT NULL,
    home TEXT, away TEXT, tip_off_utc TEXT,
    ticker TEXT, ask_cents INTEGER,
    action TEXT NOT NULL CHECK (action IN ('buy', 'skip')),
    reason TEXT NOT NULL,
    shares INTEGER, limit_price INTEGER,
    balance_cents INTEGER, equity_cents INTEGER,
    band_min INTEGER, band_max INTEGER, fraction REAL,
    dry_run INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER REFERENCES decisions(id),
    ts TEXT NOT NULL,
    ticker TEXT NOT NULL,
    client_order_id TEXT NOT NULL,
    order_id TEXT,
    count INTEGER NOT NULL,
    limit_price INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    filled INTEGER,
    status TEXT,
    avg_fill_cents REAL,
    updated_ts TEXT,
    resolved_via TEXT
);
CREATE INDEX IF NOT EXISTS idx_orders_order_id ON orders(order_id);
CREATE INDEX IF NOT EXISTS idx_orders_client_order_id ON orders(client_order_id);
CREATE TABLE IF NOT EXISTS settlements (
    order_pk INTEGER PRIMARY KEY REFERENCES orders(id),
    ts TEXT NOT NULL,
    result TEXT NOT NULL,
    filled INTEGER NOT NULL,
    fee_cents INTEGER NOT NULL,
    pnl_cents INTEGER NOT NULL,
    source TEXT,
    avg_entry_cents REAL
);
CREATE TABLE IF NOT EXISTS kalshi_fills (
    fill_id TEXT PRIMARY KEY,
    order_id TEXT,
    ticker TEXT,
    count INTEGER NOT NULL,
    price_cents INTEGER NOT NULL,
    side TEXT,
    action TEXT,
    fee_cents INTEGER,
    ts TEXT
);
CREATE INDEX IF NOT EXISTS idx_kalshi_fills_order_id ON kalshi_fills(order_id);
CREATE TABLE IF NOT EXISTS paper_trades (
    decision_id INTEGER PRIMARY KEY REFERENCES decisions(id),
    ts TEXT NOT NULL,
    ticker TEXT NOT NULL,
    entry_cents INTEGER NOT NULL,
    result TEXT NOT NULL,
    fee_cents INTEGER NOT NULL,
    pnl_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    ts TEXT NOT NULL,
    balance_cents INTEGER, open_cost_cents INTEGER, equity_cents INTEGER,
    peak_cents INTEGER, drawdown_pct REAL
);
CREATE TABLE IF NOT EXISTS events (
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portfolio_lots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    price INTEGER NOT NULL,
    qty INTEGER NOT NULL,
    time REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS schedule_games (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT NOT NULL UNIQUE,
    home_team TEXT, away_team TEXT, tip_off_utc TEXT, trigger_time_utc TEXT,
    fired INTEGER NOT NULL DEFAULT 0
);
"""

# kv keys
KV_PEAK = "high_water_peak_cents"
KV_SCHEDULE_DATE = "schedule_date"
KV_ALIVE = "bot_alive_at"             # UTC ISO, refreshed every ~60 s by the bot's liveness job


# --- schema migrations (PRAGMA user_version) ---
# SCHEMA above always describes the FINAL shape (new columns appended at the end, in
# the same order the steps below add them), so a fresh DB and a migrated old DB end up
# with an identical table_info. Each step is idempotent (columns are only added when
# missing) and the whole run is one transaction together with the user_version bump.

def _columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _add_columns(conn, table, columns):
    have = _columns(conn, table)
    for name, decl in columns:
        if name not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _migrate_1_order_lifecycle(conn):
    """G4: order lifecycle columns, settlement provenance, kalshi_fills table."""
    _add_columns(conn, "orders", [("status", "TEXT"), ("avg_fill_cents", "REAL"),
                                  ("updated_ts", "TEXT"), ("resolved_via", "TEXT")])
    _add_columns(conn, "settlements", [("source", "TEXT"), ("avg_entry_cents", "REAL")])
    conn.execute(
        "CREATE TABLE IF NOT EXISTS kalshi_fills ("
        " fill_id TEXT PRIMARY KEY, order_id TEXT, ticker TEXT, count INTEGER NOT NULL,"
        " price_cents INTEGER NOT NULL, side TEXT, action TEXT, fee_cents INTEGER, ts TEXT)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_kalshi_fills_order_id ON kalshi_fills(order_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_client_order_id ON orders(client_order_id)")


MIGRATIONS = [            # (target user_version, step), ascending
    (1, _migrate_1_order_lifecycle),
]
SCHEMA_VERSION = MIGRATIONS[-1][0]
