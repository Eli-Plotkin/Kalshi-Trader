"""NBA price-segment bot — fires 15 minutes before tipoff and buys favorites
whose pre-game YES ask falls inside a configurable price band, sized as a
fraction of EQUITY (cash plus capital at risk), capped by cash and an exposure cap.

All strategy parameters (band edges, sizing, drawdown limits) come from the `STRATEGY_*`
variables in `.env`, read once at startup by `trader.engine.settings`. The repo's defaults are
deliberately neutral placeholders — use `misprice_discovery/` tools to research your own band
before configuring. Any band is a hypothesis to test, not a proven edge.

This module starts the bot and runs its loop. The rest is split by job: `planner` (the daily
plan), `cycle` (one decision pass per game), `orders` (fill checks, position sync, resolving
unknown orders), `settlement`, `health` (the periodic job), `killswitch` (local and remote
pause), `records` (ledger writes) and `state` (what the running bot shares between jobs).

Dry-run is the default: the full pipeline runs against live Kalshi data but no
order is placed and no position is held. A dry run is NOT stateless: it records
decisions, equity snapshots, events, paper trades, the drawdown peak and the schedule
in the SQLite ledger (it never marks a game fired, so it cannot suppress a live run).
Pass `--live` to trade real money. See docs/system-architecture.md for the full picture.
"""
import argparse
import os
import time
import logging
import sys
from logging.handlers import RotatingFileHandler

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED
from apscheduler.triggers.cron import CronTrigger

from trader.kalshi.trade import KalshiClient
from trader.ledger.lock import InstanceLock, InstanceLockError
from trader.ledger.write import Ledger
from trader.engine import alerts
from trader.engine.portfolio import HighWaterMark, Portfolio
from trader.engine.settings import load_settings
from nba_trading import health, killswitch, orders, planner, records, state


def _configure_logging():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s',
        handlers=[
            RotatingFileHandler("trade_bot.log", maxBytes=5*1024*1024, backupCount=3),
            logging.StreamHandler(sys.stdout)
        ]
    )


def liveness_job():
    """Refresh the bot-alive beacon file next to the ledger (see trader/engine/liveness.py).

    It is a file, not a ledger row: a row would count as a data change and make the replicator upload
    a full snapshot every minute. Errors are logged, never raised."""
    try:
        from trader.engine import liveness
        liveness.touch(liveness.alive_path(state.SETTINGS.LEDGER_FILE))
    except Exception:
        logging.exception("liveness write failed")


def _register_liveness_job(scheduler):
    scheduler.add_job(liveness_job, 'interval', seconds=state.SETTINGS.LIVENESS_INTERVAL_SECONDS,
                      id='liveness', replace_existing=True,
                      misfire_grace_time=state.SETTINGS.LIVENESS_MISFIRE_GRACE_SECONDS, coalesce=True)


def _confirm_live(env_name, base_url, input_fn=input):
    """Require the operator to type LIVE before real-money trading starts."""
    print("\n" + "=" * 60)
    print(f"  REAL MONEY: Kalshi env = {env_name.upper()}  ({base_url})")
    print(f"  band {state.SETTINGS.FAVORITE_PRICE_MIN}-{state.SETTINGS.FAVORITE_PRICE_MAX}c | "
          f"{state.SETTINGS.BANKROLL_FRACTION:.0%} of equity per trade | "
          f"exposure cap {state.SETTINGS.MAX_EXPOSURE_PCT:.0f}% | "
          f"breaker {state.SETTINGS.MAX_DRAWDOWN_PCT:.0f}% drawdown")
    print(f"  Stop new orders any time:  touch {state.SETTINGS.KILL_SWITCH_FILE}")
    print("=" * 60)
    # Headless deployments (containers) have no terminal: BOT_LIVE_CONFIRM=LIVE in the
    # environment is the explicit, deliberate equivalent of typing LIVE.
    if os.environ.get("BOT_LIVE_CONFIRM") == "LIVE":
        print("  Confirmed via BOT_LIVE_CONFIRM=LIVE")
        return True
    try:
        return input_fn("Type LIVE to place real orders: ").strip() == "LIVE"
    except EOFError:
        return False


def check_clock_skew(client, dry_run):
    """Compare the local clock to Kalshi's (request signatures are timestamped).

    Warns above CLOCK_SKEW_WARN_SECONDS; in LIVE mode exits above
    CLOCK_SKEW_MAX_LIVE_SECONDS. A failed check only logs a warning. Returns the
    measured skew in seconds, or None if it could not be measured.
    """
    try:
        skew = client.clock_skew_seconds()
    except Exception as e:
        logging.warning(f"Clock-skew check failed ({e}); continuing without it.")
        return None
    if abs(skew) > state.SETTINGS.CLOCK_SKEW_MAX_LIVE_SECONDS and not dry_run:
        msg = (f"Local clock is off by {skew:+.1f}s vs Kalshi (limit "
               f"{state.SETTINGS.CLOCK_SKEW_MAX_LIVE_SECONDS:.0f}s in LIVE mode); signed requests "
               f"would be rejected. Fix NTP and restart. Refusing to start.")
        logging.critical(msg)
        records.event("CRITICAL", "clock_skew", msg)
        sys.exit(msg)
    if abs(skew) > state.SETTINGS.CLOCK_SKEW_WARN_SECONDS:
        logging.warning(f"Local clock is off by {skew:+.1f}s vs Kalshi "
                        f"(warn above {state.SETTINGS.CLOCK_SKEW_WARN_SECONDS:.0f}s).")
        records.event("WARNING", "clock_skew", f"{skew:+.1f}s")
    else:
        logging.info(f"Clock skew vs Kalshi: {skew:+.2f}s")
    return skew


def run_bot(dry_run=True, settings=None):
    """Run the bot. `settings` are the ones loaded at startup; None loads them now."""
    if settings is None:
        settings = load_settings()
    state.SETTINGS = settings
    alerts.configure(settings)

    _configure_logging()

    # One bot per database: a second process would double-trade and race on state.
    lock = InstanceLock(state.SETTINGS.LEDGER_FILE)
    try:
        lock.acquire()
    except InstanceLockError as e:
        logging.critical(str(e))
        sys.exit(f"Refusing to start: {e} Stop the other instance first.")
    try:
        _run_locked(dry_run, settings.API_KEY_ID, settings.BASE_URL, settings.KALSHI_ENV,
                    settings.PRIVATE_KEY_PATH)
    finally:
        lock.release()


def _run_locked(dry_run, API_KEY_ID, BASE_URL, KALSHI_ENV, PRIVATE_KEY_PATH):
    logging.info(f"Mode: {'DRY RUN (no orders)' if dry_run else 'LIVE — REAL MONEY'} | env={KALSHI_ENV} ({BASE_URL})")
    client = KalshiClient(
        base_url=BASE_URL,
        key_id=API_KEY_ID,
        key_file_path=PRIVATE_KEY_PATH,
    )
    state.LEDGER = Ledger(state.SETTINGS.LEDGER_FILE)
    state.DRY_RUN = bool(dry_run)
    try:
        killswitch.start_control_poller()
        check_clock_skew(client, dry_run)
        records.event("INFO", "startup", f"mode={'dry' if dry_run else 'LIVE'} env={KALSHI_ENV} "
               f"band={state.SETTINGS.FAVORITE_PRICE_MIN}-{state.SETTINGS.FAVORITE_PRICE_MAX} frac={state.SETTINGS.BANKROLL_FRACTION}")
        # Legacy JSON files are imported once into the (empty) SQLite tables, never modified.
        state.LEDGER.import_legacy_schedule(state.SETTINGS.SCHEDULE_FILE)
        portfolio = Portfolio(filename=state.SETTINGS.PORTFOLIO_FILE, ledger=state.LEDGER)
        high_water = HighWaterMark(filename=state.SETTINGS.HIGH_WATER_FILE, ledger=state.LEDGER)
        _run_loop(client, portfolio, high_water, dry_run)
    finally:
        killswitch.stop_control_poller()
        state.LEDGER.close()
        state.LEDGER = None


def _on_scheduler_event(event):
    """A job that missed its window (machine asleep, overloaded) or crashed must be visible.

    APScheduler drops a missed job silently otherwise: a missed pre-game job is a game we never
    looked at, and nothing in the ledger would say so.
    """
    if event.code == EVENT_JOB_MISSED:
        records.event("ERROR", "job_missed", f"job {event.job_id} missed its run window (machine asleep or overloaded?)")
    else:
        records.event("ERROR", "job_error", f"job {event.job_id} raised: {getattr(event, 'exception', None)}")


def _run_loop(client, portfolio, high_water, dry_run):
    # Initialize high-water mark on first run.
    initial_balance = client.get_balance()
    if initial_balance is not None:
        high_water.update(initial_balance, portfolio.has_any_positions())
        logging.info(
            f"Startup: balance ${initial_balance/100:,.2f}, "
            f"peak ${(high_water.peak() or 0)/100:,.2f}, "
            f"drawdown {high_water.drawdown_pct(initial_balance):.1f}%"
        )

    scheduler = BackgroundScheduler(timezone='UTC')
    scheduler.add_listener(_on_scheduler_event, EVENT_JOB_MISSED | EVENT_JOB_ERROR)
    scheduler.start()
    state.SCHEDULER = scheduler

    liveness_job()                                   # alive from the first second (job registered below)

    logging.info(
        f"NBA Price-Segment Bot Initialized | band {state.SETTINGS.FAVORITE_PRICE_MIN}-"
        f"{state.SETTINGS.FAVORITE_PRICE_MAX}¢ | sizing {state.SETTINGS.BANKROLL_FRACTION:.0%} "
        f"of equity | max drawdown {state.SETTINGS.MAX_DRAWDOWN_PCT}%"
    )

    # Before anything new is scheduled: learn the outcome of any order we lost track of, and
    # re-create the post-tip fill checks (the scheduler's job store is in memory).
    try:
        orders.recover_orders(client, portfolio, scheduler)
    except Exception:
        logging.exception("startup order recovery failed")
        records.event("ERROR", "startup_recovery_failed", "see trade_bot.log")

    health.health_job(client, portfolio, high_water, dry_run)
    health.register_health_job(scheduler, client, portfolio, high_water, dry_run)

    # Bounded first read of the control channel BEFORE any game is scheduled (and so before a missed
    # game can fire immediately). Live + unreadable => orders stay refused until a read succeeds.
    killswitch.first_control_read(dry_run)

    planner.setup_daily_schedule(client, portfolio, high_water, scheduler, dry_run)

    # Daily re-plan at 00:05 UTC as a wall-clock cron job, NOT a sleep loop: time.sleep stops
    # counting while a laptop sleeps, which delayed the rollover by ~16h. A cron job also catches
    # up (within the grace window) when the machine wakes.
    scheduler.add_job(
        planner.setup_daily_schedule, CronTrigger(hour=0, minute=5, timezone='UTC'),
        args=[client, portfolio, high_water, scheduler, dry_run],
        id='rollover', replace_existing=True, misfire_grace_time=3600, coalesce=True,
    )
    _register_liveness_job(scheduler)                # every LIVENESS_INTERVAL_SECONDS (60 s)

    crashed = False
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        logging.warning("Bot stopped manually.")
    except Exception as e:
        logging.error(f"CRITICAL CRASH: {e}", exc_info=True)
        records.event("CRITICAL", "bot_crash", f"{type(e).__name__}: {e}")
        crashed = True
    finally:
        scheduler.shutdown()
        state.SCHEDULER = None
        alerts.flush()
    if crashed:
        sys.exit(1)                      # non-zero so the supervisor / healthcheck sees it


def main(argv=None):
    """The command line: `python -m nba_trading.main [--live]`. Loads the settings once, here, and passes
    them down."""
    parser = argparse.ArgumentParser(description="NBA price-segment bot")
    parser.add_argument("--live", action="store_true",
                        help="Place real orders. Default is dry-run.")
    args = parser.parse_args(argv)
    state.SETTINGS = load_settings()           # once, at startup; run_bot passes it down
    if args.live:
        if not _confirm_live(state.SETTINGS.KALSHI_ENV, state.SETTINGS.BASE_URL):
            sys.exit("Live trading not confirmed -- exiting without placing orders.")
    run_bot(dry_run=not args.live, settings=state.SETTINGS)
