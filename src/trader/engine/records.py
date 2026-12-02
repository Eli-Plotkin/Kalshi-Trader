"""What the bot writes to its ledger as it works: events (also pushed as alerts), decisions, equity
snapshots, and the daily schedule. Every helper is best-effort or a clear error when there is no ledger.
"""
import logging


from trader.engine import alerts
from trader.engine import state


def event(level, kind, message):
    """Record an operator-visible event in the ledger and push an alert (both best-effort)."""
    if state.LEDGER is not None:
        try:
            state.LEDGER.record_event(level, kind, message)
        except Exception:
            logging.exception("ledger event write failed")
    if kind != "heartbeat":                      # heartbeats go to the dead-man's switch instead
        alerts.notify(level, kind, message)


def decision(game, action, reason, dry_run, **ctx):
    """Record one decision row; returns its id (or None). Never raises."""
    if state.LEDGER is None:
        return None
    try:
        return state.LEDGER.record_decision(
            game_id=game['game_id'], home=game['home_team'], away=game['away_team'],
            tip_off_utc=game['tip_off_utc'], action=action, reason=reason, dry_run=dry_run,
            band_min=state.SETTINGS.FAVORITE_PRICE_MIN, band_max=state.SETTINGS.FAVORITE_PRICE_MAX,
            fraction=state.SETTINGS.BANKROLL_FRACTION, **ctx)
    except Exception:
        logging.exception("ledger decision write failed")
        return None


def equity_snapshot(balance_cents, open_cost, equity_cents, high_water):
    if state.LEDGER is None:
        return
    try:
        state.LEDGER.record_snapshot(balance_cents, open_cost, equity_cents, high_water.peak(),
                               high_water.drawdown_pct(equity_cents))
    except Exception:
        logging.exception("ledger snapshot write failed")


# --- Schedule persistence ---

# The schedule lives in the SQLite database (tables schedule_games + kv), the same
# file as the ledger. runner.run_bot() sets state.LEDGER; code that calls these without one
# (there is no JSON fallback any more) gets a clear error rather than silent loss.

def _state_db():
    if state.LEDGER is None:
        raise RuntimeError("state database not initialised (state.LEDGER is None)")
    return state.LEDGER


def load_schedule():
    """-> {'date': 'YYYY-MM-DD', 'games': {game_id: entry}} or {} if none saved."""
    return _state_db().get_schedule()


def save_schedule(schedule):
    """Atomically replace the saved schedule."""
    _state_db().replace_schedule(schedule)


def mark_game_fired(game_id):
    _state_db().mark_game_fired(game_id)
