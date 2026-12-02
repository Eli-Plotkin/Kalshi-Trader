"""Restore the ledger from the latest published snapshot: the command line.

    python -m nba_trading.replication.restore --to /app/data/nba_ledger.sqlite [--force]

Builds the store from the REPLICATION_* settings and runs trader.ledger.replication.restore, which
explains what it checks and what it refuses.
"""
from __future__ import annotations

import argparse
import sys

from nba_trading.replication.store import store_from_env
from trader.ledger.replication.restore import RestoreError, restore


def main(argv=None, out=None):
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description="Restore the ledger from the latest published snapshot.")
    ap.add_argument("--to", required=True, help="path of the ledger to create, e.g. /app/data/nba_ledger.sqlite")
    ap.add_argument("--force", action="store_true", help="replace an existing ledger (it is kept as .bak-<time>)")
    args = ap.parse_args(argv)

    store = store_from_env()
    if store is None:
        print("Replication is not configured: set REPLICATION_BUCKET (and keys) or REPLICATION_LOCAL_DIR.", file=out)
        return 2
    try:
        info = restore(store, args.to, force=args.force)
    except RestoreError as e:
        print(f"RESTORE REFUSED: {e}", file=out)
        return 1
    age = info["snapshot_age_seconds"]
    print(f"Restored {info['target']}", file=out)
    print(f"  snapshot #{info['seq']} taken {info['generated_at']}"
          + (f" ({age:.0f} s old: rows written since are lost)" if age is not None else ""), file=out)
    print(f"  rows: {info['counts']}", file=out)
    if info["backup"]:
        print(f"  previous ledger kept as {info['backup']}", file=out)
    print("Next: make sure the OLD server is stopped, then start the bot. It will ask Kalshi about any "
          "order whose outcome the restored ledger does not know.", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
