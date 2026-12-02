"""Ledger publisher command line (docs/design-replication.md section 5).

    python -m nba_trading.replication.publisher [--db PATH] [--once] [--healthcheck]

Reads the REPLICATION_* settings and runs trader.ledger.replication.publisher with the bot's alerts
(trader.engine.alerts) and liveness beacon (trader.engine.liveness) as its callbacks.
"""

from __future__ import annotations

import argparse
import logging
import os

from trader.engine import alerts
from trader.ledger.replication.publisher import (
    DEFAULT_ALERT_AFTER_SECONDS, DEFAULT_HEARTBEAT_SECONDS, DEFAULT_TICK_SECONDS, logger, publish_once,
    run_forever, status_healthy)
from trader.ledger.replication.snapshot import DEFAULT_KEEP
from trader.engine.settings import load_settings


# --- CLI -----------------------------------------------------------------------------------------

def read_beacon(db_path):
    """The bot's liveness beacon next to the ledger (trader/engine/liveness.py), or None."""
    from trader.engine import liveness
    return liveness.read(liveness.alive_path(db_path))


def _env_float(name, default):
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


def main(argv=None):
    from nba_trading.replication.store import store_from_env

    parser = argparse.ArgumentParser(description="Publish ledger snapshots to object storage.")
    parser.add_argument("--db", default=None, help="ledger path (default: LEDGER_FILE env or data/nba_ledger.sqlite)")
    parser.add_argument("--once", action="store_true", help="publish once and exit (0 = ok)")
    parser.add_argument("--healthcheck", action="store_true",
                        help="exit 0 if the status file shows a recent success, else 1")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    status_file = os.environ.get("REPLICATION_STATUS_FILE") or None
    alert_after = _env_float("REPLICATION_ALERT_AFTER_SECONDS", DEFAULT_ALERT_AFTER_SECONDS)
    if args.healthcheck:
        if not status_file:
            return 1
        return 0 if status_healthy(status_file, max(alert_after, 60.0)) else 1

    store = store_from_env()
    if store is None:
        logger.error("replication is not configured (set REPLICATION_BUCKET or REPLICATION_LOCAL_DIR)")
        return 2
    db_path = args.db or os.environ.get("LEDGER_FILE") or os.path.join("data", "nba_ledger.sqlite")
    keep = int(_env_float("REPLICATION_KEEP_SNAPSHOTS", DEFAULT_KEEP))
    if args.once:
        try:
            m = publish_once(store, db_path, keep=keep)
        except Exception as exc:
            logger.error("publish failed: %s", exc)
            return 1
        logger.info("published seq %d", m.seq)
        return 0
    alerts.configure(load_settings(require_credentials=False))
    run_forever(store, db_path,
                tick_seconds=_env_float("REPLICATION_TICK_SECONDS", DEFAULT_TICK_SECONDS),
                heartbeat_seconds=_env_float("REPLICATION_HEARTBEAT_SECONDS", DEFAULT_HEARTBEAT_SECONDS),
                keep=keep, alert_after_seconds=alert_after, status_file=status_file,
                on_alert=alerts.notify, read_alive=read_beacon)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
