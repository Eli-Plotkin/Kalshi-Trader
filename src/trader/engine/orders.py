"""Orders after the decision: fill checks, syncing positions with Kalshi, adopting positions the bot
did not know about, and resolving orders whose outcome is unknown (always by asking Kalshi, never by
re-sending).
"""
import logging
from datetime import datetime, timezone, timedelta

from apscheduler.triggers.date import DateTrigger

from trader.engine import records, state


NBA_SERIES_PREFIX = "KXNBAGAME-"


PROVISIONAL_NOT_FOUND_HOURS = 48


INFLIGHT_GRACE_SECONDS = 90          # a 'submitting' row younger than this may still have its POST in flight


_WARNED_FOREIGN = set()          # tickers already reported as non-NBA positions (avoid event spam)


def confirm_fill_job(client, portfolio, ticker, order_id, shares_attempted):
    """Post-tip check: record what Kalshi says about the order, then let Kalshi's positions
    correct our lots (an unfilled order expired at tip-off; a partial fill leaves fewer contracts).

    The authority for 'what do we hold' is Kalshi's position list, not the fill count in the
    order payload: a missing field parses as 0 and must never be able to delete a real position.
    """
    try:
        order = client.get_order(order_id)
    except Exception as e:
        logging.error(f"FILL CHECK FAILED for {ticker} order {order_id}: {e}. "
                      f"The health job will reconcile positions.")
        records.event("ERROR", "fill_check_failed", f"{ticker} {order_id}: {e}")
        return
    if order is None:
        logging.error(f"FILL CHECK: Kalshi has no order {order_id} for {ticker}.")
        records.event("ERROR", "fill_check_no_order", f"{ticker} {order_id}")
        return

    filled = order.get("filled")
    if state.LEDGER is not None:
        try:
            row = state.LEDGER.order_by_order_id(order_id)
            if row is not None:
                state.LEDGER.apply_order_state(row["id"], order_id, order.get("status"), filled,
                                         order.get("avg_fill_cents"), "lookup")
        except ValueError as e:                     # e.g. already settled: nothing to update
            logging.info(f"Fill check: ledger left unchanged ({e})")
        except Exception:
            logging.exception("ledger fill update failed")

    if not state.TRADE_LOCK.acquire(timeout=state.SETTINGS.TRADE_LOCK_TIMEOUT_SECONDS):
        logging.error(f"Fill check for {ticker}: trade lock busy; the health job will reconcile.")
        return
    try:
        # Tip-off has passed, so THIS order can no longer be resting: give only its ticker zero grace.
        # Other games' orders may still be resting and keep their normal grace.
        sync_positions(client, portfolio, grace_overrides={ticker: 0}, scheduler=state.SCHEDULER)
    except Exception as e:
        logging.error(f"Fill check for {ticker}: position sync failed ({e}); health job will retry.")
        records.event("ERROR", "reconcile_failed", f"fill check {ticker}: {e}")
        return
    finally:
        state.TRADE_LOCK.release()

    if not filled:
        logging.warning(f"ORDER EXPIRED UNFILLED: {ticker} (status {order.get('status')})")
    elif filled < shares_attempted:
        logging.info(f"PARTIAL FILL: {ticker} | {filled}/{shares_attempted} shares")
    else:
        logging.info(f"FILL CONFIRMED: {ticker} | {filled}/{shares_attempted} shares filled")


def schedule_fill_check(scheduler, client, portfolio, ticker, order_id, shares, tip_off_dt):
    """Queue the post-tip fill check (tip-off + 2 min, or shortly from now if that has passed)."""
    if scheduler is None:
        logging.warning(f"No scheduler available; fill check for {ticker} order {order_id} not queued "
                        f"(the health job still reconciles and settles it).")
        return None
    now = datetime.now(timezone.utc)
    run_at = max((tip_off_dt + timedelta(minutes=2)) if tip_off_dt else now + timedelta(minutes=2),
                 now + timedelta(seconds=10))
    scheduler.add_job(
        confirm_fill_job,
        trigger=DateTrigger(run_date=run_at),
        args=[client, portfolio, ticker, order_id, shares],
        id=f"confirm-{order_id}", replace_existing=True,
        misfire_grace_time=state.SETTINGS.CONFIRM_FILL_MISFIRE_GRACE_SECONDS, coalesce=True,
    )
    logging.info(f"Fill check scheduled for {run_at.isoformat()} UTC")
    return run_at


def _kalshi_positions(client):
    """Positions Kalshi says we hold: {ticker: {"position": int, "exposure_cents": int | None}}.

    YES-long only (the bot never buys NO). Raises if the fetch fails, so callers can tell
    'no positions' from 'could not ask'.
    """
    out = {}
    for p in client.list_positions_detailed():
        qty = p.get("position") or 0
        if p.get("ticker") and qty > 0:
            out[p["ticker"]] = {"position": int(qty), "exposure_cents": p.get("exposure_cents")}
    return out


def _kalshi_holdings(client):
    """Map ticker -> YES contracts held, per Kalshi. Raises if the fetch fails."""
    return {t: d["position"] for t, d in _kalshi_positions(client).items()}


def _adopt_unknown_positions(client, portfolio, positions, scheduler=None):
    """Positions Kalshi holds that we have no lot for.

    - A ticker with an unresolved order (submitting/unconfirmed/not_found) is (almost certainly)
      THAT order filling. Ask Kalshi to resolve it; never create a second ledger row for the trade.
    - Otherwise an NBA position becomes ours (lot + ledger row) so it counts toward exposure and
      settles; anything that is not an NBA game market is only reported.
    Returns the tickers adopted as NEW trades.
    """
    adopted = []
    try:
        unresolved = state.LEDGER.unresolved_orders_by_ticker() if state.LEDGER is not None else {}
    except Exception:
        # A broken ledger must never block trading or accounting; without it we simply cannot
        # attribute positions to lost orders this cycle.
        logging.warning("Ledger unavailable for the unresolved-order check; skipping attribution.", exc_info=True)
        unresolved = {}
    for ticker, pos in positions.items():
        if portfolio.has_position(ticker):
            continue
        qty, exposure = pos["position"], pos.get("exposure_cents")
        price = round(exposure / qty) if exposure is not None and qty else 100   # 100 = worst case

        if unresolved.get(ticker):
            for row in unresolved[ticker]:
                resolve_order(client, portfolio, scheduler, row["id"], "lookup", announce_not_found=False)
            if not portfolio.has_position(ticker):
                # Lookup could not place it. The exposure is real, so carry it; the ledger row stays
                # unresolved and the fills (when they sync) will be attributed to it.
                portfolio.add_position(ticker, price, qty)
                records.event("WARNING", "position_without_order",
                       f"{ticker}: Kalshi holds {qty} contracts for an order the lookup cannot find yet; "
                       f"carrying the exposure, will attribute it from fills")
            continue

        if not ticker.startswith(NBA_SERIES_PREFIX):
            if ticker not in _WARNED_FOREIGN:
                _WARNED_FOREIGN.add(ticker)
                records.event("WARNING", "foreign_position",
                       f"{ticker}: {qty} held on Kalshi, not an NBA game market; "
                       f"counted in equity but not managed")
            continue

        portfolio.add_position(ticker, price, qty)
        if state.LEDGER is not None:
            try:
                tracked = any(r["ticker"] == ticker for r in state.LEDGER.open_orders())
                if not tracked:
                    state.LEDGER.adopt_order(ticker, None, qty, price, limit_price=price)
            except Exception:
                logging.exception("ledger adoption failed")
        records.event("ERROR", "position_adopted",
               f"{ticker}: Kalshi holds {qty} contracts the bot had no record of; adopted at {price}c")
        adopted.append(ticker)
    return adopted


def sync_positions(client, portfolio, grace_seconds=1800, adopt=True, grace_overrides=None,
                    scheduler=None):
    """One Kalshi fetch: correct local lots toward Kalshi, and adopt positions we didn't know.

    `grace_overrides` ({ticker: seconds}) lets a post-tip fill check drop ONLY its own ticker's
    resting lot, not other games'. Returns (positions, dropped, adopted). Raises if the fetch
    fails; callers decide whether that blocks a trade (it does) or just skips an accounting
    cycle. Call under state.TRADE_LOCK.
    """
    positions = _kalshi_positions(client)
    dropped = portfolio.reconcile({t: d["position"] for t, d in positions.items()},
                                  grace_seconds=grace_seconds, grace_overrides=grace_overrides)
    adopted = _adopt_unknown_positions(client, portfolio, positions, scheduler) if adopt else []
    if dropped:
        logging.info(f"Reconciled: dropped settled/unfilled positions {dropped}")
    return positions, dropped, adopted


def parse_utc(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def resolve_order(client, portfolio, scheduler, order_pk, via="lookup", announce_not_found=True):
    """Answer 'did this order land?' by ASKING KALSHI. Never sends an order.

    Returns "placed" (Kalshi has it; ledger, portfolio and fill check now track it),
    "not_found" (Kalshi shows no such order *so far*) or "unresolved" (the lookup itself failed;
    the row stays as it was for the next health cycle/startup).

    `not_found` is provisional: a POST that timed out on our side can still be processed a moment
    later and listings can lag, so the health job keeps re-checking young not_found rows and a
    later hit upgrades the row to `placed`. It is never an invitation to re-send.
    """
    if state.LEDGER is None:
        return "unresolved"
    row = state.LEDGER.get_order_row(order_pk)
    if row is None:
        return "unresolved"
    ticker, coid = row["ticker"], row["client_order_id"]
    try:
        found = client.get_order_by_client_id(coid, ticker=ticker)
    except Exception as e:
        logging.error(f"Order lookup failed for {coid}: {e}")
        records.event("ERROR", "order_lookup_failed",
               f"{coid}: {e}. Order stays unconfirmed; will retry. Check Kalshi manually if this persists.")
        return "unresolved"
    if found is None:
        if row["outcome"] != "not_found":
            try:
                state.LEDGER.set_order_outcome(order_pk, "not_found")
            except ValueError as e:
                logging.warning(f"Could not mark {coid} not_found: {e}")
        if announce_not_found:
            records.event("ERROR", "order_not_found",
                   f"{ticker}: Kalshi shows no order {coid} (yet). NOT re-sending; will keep re-checking "
                   f"for {PROVISIONAL_NOT_FOUND_HOURS}h in case it was processed late.")
        return "not_found"

    try:
        state.LEDGER.apply_order_state(order_pk, found["order_id"], found.get("status"), found.get("filled"),
                                 found.get("avg_fill_cents"), via)
    except ValueError as e:
        logging.warning(f"Could not apply Kalshi state to {coid}: {e}")
    if not portfolio.has_position(ticker):
        qty = found.get("filled") or found.get("remaining") or row["count"]
        portfolio.add_position(ticker, row["limit_price"], qty)
    tip = parse_utc(state.LEDGER.order_tip_off(order_pk))
    schedule_fill_check(scheduler, client, portfolio, ticker, found["order_id"], row["count"], tip)
    logging.critical(f"ORDER RECOVERED: {coid} exists on Kalshi (status {found.get('status')}, "
                     f"{found.get('filled')} filled). Now tracking it.")
    records.event("WARNING", "order_recovered",
           f"{ticker}: order {found['order_id']} was ambiguous; Kalshi confirms it "
           f"({found.get('status')}, {found.get('filled')} filled)")
    return "placed"


def _age_seconds(row):
    ts = parse_utc(row["updated_ts"] or row["ts"])
    return (datetime.now(timezone.utc) - ts).total_seconds() if ts else float("inf")


def resolve_pending(client, portfolio, scheduler):
    """Resolve orders whose outcome we do not know yet, plus young `not_found` ones (a late hit
    upgrades them). Run under state.TRADE_LOCK so it cannot race an order being placed right now; a
    'submitting' row that is still within the POST's own window is left alone."""
    if state.LEDGER is None:
        return
    for row in state.LEDGER.orders_needing_resolution():
        if row["outcome"] == "submitting" and _age_seconds(row) < INFLIGHT_GRACE_SECONDS:
            continue
        resolve_order(client, portfolio, scheduler, row["id"], "lookup")
    for row in state.LEDGER.provisional_not_found_orders(PROVISIONAL_NOT_FOUND_HOURS):
        resolve_order(client, portfolio, scheduler, row["id"], "lookup", announce_not_found=False)


def recover_orders(client, portfolio, scheduler):
    """Startup recovery: resolve every order whose outcome we never learned, and re-create the
    post-tip fill check for every open order (the scheduler's job store lives in memory).

    One bad row must not stop recovery of the rest. Returns (resolved, fill_checks_scheduled).
    """
    if state.LEDGER is None:
        return 0, 0
    resolved = 0
    for row in state.LEDGER.orders_needing_resolution():
        try:
            if resolve_order(client, portfolio, scheduler, row["id"], "startup") != "unresolved":
                resolved += 1
        except Exception:
            logging.exception(f"startup recovery failed for order {row['id']}")
    scheduled = 0
    for row in state.LEDGER.open_orders():
        try:
            oid = row["order_id"]
            if not oid or str(oid).startswith("adopted:"):
                continue
            tip = parse_utc(state.LEDGER.order_tip_off(row["id"]))
            schedule_fill_check(scheduler, client, portfolio, row["ticker"], oid, row["count"], tip)
            scheduled += 1
        except Exception:
            logging.exception(f"could not re-queue the fill check for order {row['id']}")
    if resolved or scheduled:
        logging.info(f"Startup recovery: resolved {resolved} ambiguous order(s), "
                     f"re-queued {scheduled} fill check(s).")
    return resolved, scheduled


def reconcile_ambiguous_order(client, portfolio, ticker, shares, limit_price):
    """LEGACY fallback, used only when the ledger itself is unavailable (no order row to resolve).

    Check Kalshi's actual positions; if we hold the ticker, record it locally. Otherwise leave a
    CRITICAL log for a human. Never retries (no double buying).
    """
    try:
        held = _kalshi_positions(client).get(ticker)
    except Exception as e:
        logging.critical(f"AMBIGUOUS ORDER for {ticker}: could not read positions ({e}). VERIFY MANUALLY.")
        return
    if held:
        qty = held["position"]
        logging.critical(f"AMBIGUOUS ORDER for {ticker} actually landed ({qty} held). "
                         f"Recording position locally.")
        portfolio.add_position(ticker, limit_price, qty)
    else:
        logging.critical(
            f"AMBIGUOUS ORDER for {ticker}: placement failed and no position "
            f"found on Kalshi. It may still be resting or settle late -- "
            f"VERIFY MANUALLY. Not retrying."
        )
