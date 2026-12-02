"""The periodic health job: resolve unknown orders, sync positions, record equity from Kalshi's own
numbers, settle finished games, and send the heartbeat and dead-man's-switch ping.
"""
import logging


from trader.engine import alerts
from trader.engine import orders, records, settlement, state


HEALTH_LOCK_TIMEOUT_SECONDS = 30


def register_health_job(scheduler, client, portfolio, high_water, dry_run=False):
    scheduler.add_job(health_job, 'interval', minutes=30,
                      args=[client, portfolio, high_water, dry_run],
                      id='health', replace_existing=True,
                      misfire_grace_time=state.SETTINGS.HEALTH_MISFIRE_GRACE_SECONDS, coalesce=True)


def health_job(client, portfolio, high_water, dry_run=False):
    """Periodic: heartbeat, equity snapshot from Kalshi's own numbers, settle finished games."""
    try:
        balance = client.get_balance()
        healthy = balance is not None
        if balance is None:
            records.event("ERROR", "balance_fetch_failed", "health job")
        else:
            # Everything that reads or changes positions and orders happens under the trade lock, so
            # it cannot interleave with an order being placed: (1) resolve orders whose outcome is
            # unknown, FIRST, so positions and fills then attach to them instead of being adopted as
            # new trades; (2) one Kalshi positions fetch to clear settled lots (G1), adopt positions
            # we never knew about (G4), and price equity from Kalshi's own numbers.
            synced, positions = False, {}
            if state.TRADE_LOCK.acquire(timeout=HEALTH_LOCK_TIMEOUT_SECONDS):
                try:
                    if state.LEDGER is not None and not dry_run:
                        orders.resolve_pending(client, portfolio, state.SCHEDULER)
                    positions, _d, _a = orders.sync_positions(client, portfolio, adopt=not dry_run,
                                                        scheduler=state.SCHEDULER)
                    synced = True
                except Exception as e:
                    healthy = False
                    logging.error(f"Health-job reconcile failed ({e}); not recording equity/peak this cycle.")
                    records.event("ERROR", "reconcile_failed", f"health job: {e}")
                finally:
                    state.TRADE_LOCK.release()
            else:
                logging.warning("Health job: trade lock busy; skipping reconcile and the equity snapshot this cycle.")
            if synced:
                open_cost, unknown = portfolio.exposure_cents(positions)
                equity = balance + open_cost
                if unknown:
                    records.event("WARNING", "equity_degraded",
                           f"Kalshi gave no cost for {unknown}; not recording a new drawdown peak")
                else:
                    high_water.update(equity, False)
                records.equity_snapshot(balance, open_cost, equity, high_water)
        settlement.settle_open_orders(client, adopt=not dry_run)
        settlement.settle_paper_trades(client)
        records.event("INFO", "heartbeat", "ok" if healthy else "degraded")
        alerts.ping_healthcheck("ok" if healthy else "fail")
    except Exception:
        logging.exception("health job failed")
        records.event("ERROR", "health_job_failed", "see trade_bot.log")
        alerts.ping_healthcheck("fail")
