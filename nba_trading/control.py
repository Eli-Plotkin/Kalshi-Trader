"""Remote pause, bot side: the admin command line and the control store from the environment.

    python -m nba_trading.control status | pause [--reason ...] | resume

The pause documents, the latch and the poller live in trader.ledger.control. The store comes from
nba_trading.replication.store (imported lazily).
"""

from __future__ import annotations

import argparse
import os
import sys

from trader.ledger.control import (
    ACK_KEY, KEY, _now_iso, _one_line, clear_ack, clear_pause, read_ack, read_state, request_pause,
    write_latch_file)
from trader.engine.settings import load_settings


# ------------------------------------------------------------------ store from env
# The store itself is built by nba_trading.replication.store.control_store_from_env (imported lazily).

def store_configured(env=None) -> bool:
    from nba_trading.replication.store import any_env_set
    env = os.environ if env is None else env
    return any_env_set(env, "CONTROL_BUCKET", "CONTROL_LOCAL_DIR", "REPLICATION_BUCKET", "REPLICATION_LOCAL_DIR")


def build_store():
    """Return the control store described by the environment, or None if none is configured.
    Exceptions from building the store propagate."""
    if not store_configured():
        return None
    from nba_trading.replication.store import control_store_from_env
    return control_store_from_env()


# ------------------------------------------------------------------ CLI

def _local_state(kill_switch) -> str:
    return "PRESENT (paused)" if os.path.exists(kill_switch) else "absent"


def _cmd_status(store, out, kill_switch) -> int:
    print(f"local latch {kill_switch}: {_local_state(kill_switch)}", file=out)
    if store is None:
        print("remote pause: not configured (CONTROL_* / REPLICATION_* bucket unset); "
              "local file only", file=out)
        return 0
    rc = 0
    try:
        state, doc = read_state(store)
    except Exception as e:
        print(f"remote pause: UNKNOWN, could not read {KEY}: {type(e).__name__}: {e}", file=out)
        rc = 1
    else:
        if state == "paused":
            print(f"remote pause: PAUSED by {_one_line(doc.get('by', '?'))} at "
                  f"{_one_line(doc.get('requested_at', '?'))} reason={_one_line(doc.get('reason', ''))!r}", file=out)
        elif state == "false":
            print('remote pause: not paused (key holds {"paused": false})', file=out)
        else:
            print("remote pause: not paused (no key)", file=out)
    try:
        ack = read_ack(store)
    except Exception as e:
        print(f"ack: UNKNOWN, could not read {ACK_KEY}: {type(e).__name__}: {e}", file=out)
        return 1
    if ack is None:
        print("ack: none", file=out)
    else:
        print(f"ack: bot acknowledged at {_one_line(ack.get('acked_at', '?'))} "
              f"(pause requested {_one_line(ack.get('pause_requested_at', '?'))}, "
              f"latched={ack.get('latched')})", file=out)
    return rc


def _cmd_pause(store, reason, out, kill_switch) -> int:
    write_latch_file(kill_switch, {"by": "cli", "requested_at": _now_iso(), "reason": reason},
                     source="manual pause")
    if not os.path.exists(kill_switch):
        print(f"could NOT create the local kill switch {kill_switch}", file=out)
        return 1
    print(f"local kill switch in place: {kill_switch}", file=out)
    if store is None:
        print("remote pause: not configured; local file only", file=out)
        return 0
    try:
        request_pause(store, by="cli", reason=reason)
    except Exception as e:
        print(f"remote pause NOT written ({type(e).__name__}: {e}); the local file is in place", file=out)
        return 1
    print("remote pause written", file=out)
    return 0


def _cmd_resume(store, out, kill_switch) -> int:
    """Clear the REMOTE key first (and the ack); remove the local file ONLY if that succeeded."""
    if store is not None:
        try:
            clear_pause(store)
        except Exception as e:
            print(f"remote pause NOT cleared ({type(e).__name__}: {e}); the local latch "
                  f"{kill_switch} is left in place and the bot stays paused", file=out)
            return 1
        print("remote pause cleared", file=out)
        try:
            clear_ack(store)
        except Exception as e:
            print(f"warning: could not delete {ACK_KEY} ({type(e).__name__}: {e}); harmless but stale", file=out)
    try:
        os.remove(kill_switch)
        print(f"local kill switch removed: {kill_switch}", file=out)
    except FileNotFoundError:
        print("local kill switch was not present", file=out)
    except OSError as e:
        print(f"could NOT remove {kill_switch} ({type(e).__name__}: {e}); the bot stays paused", file=out)
        return 1
    if store is None:
        print("remote pause: not configured; local file only", file=out)
    else:
        print("the bot notices within one poll interval", file=out)
    return 0


def main(argv=None, out=None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(prog="python -m nba_trading.control",
                                     description="Local + remote trading pause (run on the backend server)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="show the local latch, the remote flag and the bot's ack")
    p = sub.add_parser("pause", help="create the local kill switch and write the remote flag")
    p.add_argument("--reason", default="")
    sub.add_parser("resume", help="clear the remote flag, then remove the local kill switch (admin)")
    args = parser.parse_args(argv)
    kill_switch = load_settings(require_credentials=False).KILL_SWITCH_FILE
    try:
        store = build_store()
    except Exception as e:
        print(f"cannot build the control store: {type(e).__name__}: {e}", file=out)
        store = None
        if args.cmd == "resume":              # do not half-resume: leave local and remote untouched
            print("refusing to resume: the remote flag could not be cleared", file=out)
            return 2
        if args.cmd == "pause":               # pausing locally is still right; report the failure
            rc = _cmd_pause(None, args.reason, out, kill_switch)
            print("remote pause NOT written (store unavailable)", file=out)
            return rc or 1
    if args.cmd == "status":
        return _cmd_status(store, out, kill_switch)
    if args.cmd == "pause":
        return _cmd_pause(store, args.reason, out, kill_switch)
    return _cmd_resume(store, out, kill_switch)


if __name__ == "__main__":
    sys.exit(main())
