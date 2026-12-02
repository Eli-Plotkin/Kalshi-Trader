"""Whether new orders are allowed: the local STOP_TRADING file and the remote pause.

The remote-pause poller (trader.ledger.control.ControlPoller) is started, first read and stopped here; a
live bot refuses orders while the control channel is configured but not yet verified.
"""
import os
import logging


from trader.ledger.control import ControlPoller
from nba_trading.replication import store as replicate
from nba_trading import records, state


def kill_switch_source(dry_run=None):
    """Why new orders are forbidden, or None.

    "local"             the STOP_TRADING file exists (also the restart-safe latch of a remote pause)
    "remote"            a remote pause was latched by the control poller
    "remote_unverified" LIVE only: a control store is configured but no control read has succeeded yet
                        in this process (fail closed; a dry run is never blocked by this)
    ``dry_run=None`` means the mode the bot was started in (state.DRY_RUN).
    """
    if os.path.exists(state.SETTINGS.KILL_SWITCH_FILE):
        return "local"
    poller = state.CONTROL_POLLER
    if poller is not None and poller.remote_paused:
        return "remote"
    live = (not state.DRY_RUN) if dry_run is None else (not dry_run)
    if live:
        if poller is not None and not getattr(poller, "verified", True):
            return "remote_unverified"
        if poller is None and state.CONTROL_BUILD_FAILED:
            return "remote_unverified"
    return None


def kill_switch_active(dry_run=None):
    """True if new orders are forbidden: the local kill-switch file exists, a remote pause is latched,
    or (live only) the remote channel has not been verified yet. See kill_switch_source."""
    return kill_switch_source(dry_run) is not None


def start_control_poller():
    """Start the remote-pause poller if a control store is configured. Never raises: a broken or
    missing store must not crash the bot (the local kill switch still works), but a LIVE bot with a
    configured-yet-unusable control channel refuses orders (see kill_switch_source)."""
    state.CONTROL_BUILD_FAILED = False
    try:
        store = replicate.build_store()
        if store is None:
            logging.info("Remote pause disabled (no CONTROL_* / REPLICATION_* bucket configured).")
            return
        poller = ControlPoller(store, state.SETTINGS.KILL_SWITCH_FILE, interval=state.SETTINGS.CONTROL_POLL_SECONDS,
                               alert_after=state.SETTINGS.CONTROL_ALERT_AFTER_SECONDS,
                               on_event=records.event)
        state.CONTROL_POLLER = poller
        poller.start()
        logging.info("Remote pause poller started.")
    except Exception as e:
        logging.exception("could not start the remote-pause poller")
        if state.CONTROL_POLLER is None:
            state.CONTROL_BUILD_FAILED = True
        records.event("ERROR", "control_unavailable",
               f"remote pause is NOT active: {type(e).__name__}: {e}")


def first_control_read(dry_run):
    """Bounded synchronous first read of the control channel, BEFORE any game is scheduled/fired.

    Dry runs are not blocked. If the read does not succeed the poller stays unverified and a live bot
    keeps refusing orders (control_unreachable still alerts); trading resumes by itself when a later
    poll succeeds and no pause is read."""
    poller = state.CONTROL_POLLER
    if poller is None or dry_run:
        return
    if poller.verified:
        return
    try:
        ok = poller.first_poll(state.SETTINGS.CONTROL_FIRST_READ_TIMEOUT_SECONDS)
    except Exception:
        logging.exception("first control read failed")
        ok = False
    if not ok:
        logging.error("Control channel not readable at startup: refusing orders until a read succeeds.")
        records.event("ERROR", "control_unverified",
               "control channel not readable at startup; live orders are refused until it is")


def stop_control_poller():
    poller, state.CONTROL_POLLER = state.CONTROL_POLLER, None
    state.CONTROL_BUILD_FAILED = False
    if poller is not None:
        try:
            poller.stop()
        except Exception:
            logging.exception("could not stop the remote-pause poller")
