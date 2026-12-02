"""One decision pass for one game (the pre-game job): kill switch, balance and positions, circuit
breaker, favorite and band, sizing, then (live only) the order itself. Transient read failures are retried a
few times; orders never are.
"""
import time
import logging
from datetime import datetime, timezone, timedelta

from apscheduler.triggers.date import DateTrigger

from trader.engine import sizing
from trader.strategies.favorite_band import strategy
from trader.engine import killswitch, orders, records, state


# Reasons where the bot could not READ something it needs, so it never reached a decision.
# These are retried (bounded). Everything else - out of band, kill switch, breaker, an order
# attempt of any kind - is a decision or an outcome and is never retried.
TRANSIENT_SKIP_REASONS = frozenset({
    "balance_fetch_failed", "reconcile_failed", "markets_not_found",
    "no_orderbook_data", "no_ask_price",
})


def _schedule_retry(scheduler, client, portfolio, high_water, game, dry_run, attempt):
    """Queue the next evaluation if the retry budget and the clock allow. True if queued."""
    if attempt >= state.SETTINGS.PRE_GAME_MAX_RETRIES:
        return False
    tip_off = datetime.fromisoformat(game['tip_off_utc'].replace('Z', '+00:00'))
    run_at = datetime.now(timezone.utc) + timedelta(seconds=state.SETTINGS.PRE_GAME_RETRY_DELAY_SECONDS)
    if run_at > tip_off - timedelta(seconds=state.SETTINGS.PRE_GAME_RETRY_STOP_BEFORE_TIP_SECONDS):
        return False
    scheduler.add_job(
        pre_game_job, trigger=DateTrigger(run_date=run_at),
        args=[client, portfolio, high_water, scheduler, game, dry_run, attempt + 1],
        id=f"{game['game_id']}-retry{attempt + 1}", replace_existing=True,
        misfire_grace_time=state.SETTINGS.PRE_GAME_MISFIRE_GRACE_SECONDS, coalesce=True)
    logging.warning(f"Transient failure on {game['away_team']} @ {game['home_team']}; "
                    f"retry {attempt + 1}/{state.SETTINGS.PRE_GAME_MAX_RETRIES} at {run_at:%H:%M:%S} UTC.")
    return True


def _safe_mark_fired(game_id):
    """Marking can fail (disk, lock); that must never escape after an order has gone out."""
    try:
        records.mark_game_fired(game_id)
    except Exception:
        logging.critical(f"Could not mark {game_id} fired; a restart may re-evaluate it "
                         f"(the fixed client_order_id and position check prevent a double buy).",
                         exc_info=True)


def pre_game_job(client, portfolio, high_water, scheduler, game, dry_run=True, attempt=0):
    """Evaluate one game and (if live) place the order.

    Outcomes:
    - transient read failure (no decision made): retried up to PRE_GAME_MAX_RETRIES times,
      then skipped. The game is NOT marked fired while a retry is pending.
    - anything else (skip for a rule, or any order attempt): final. The game is marked fired.
    Orders are never retried. If the process dies mid-order, the restart re-fires the job
    and the deterministic client_order_id lets Kalshi reject a duplicate rather than
    double-buying. Dry runs never mark games fired.
    """
    retry_queued = False
    try:
        if state.TRADE_LOCK.acquire(timeout=state.SETTINGS.TRADE_LOCK_TIMEOUT_SECONDS):
            try:
                status = _pre_game_body(client, portfolio, high_water, scheduler, game, dry_run, attempt)
            finally:
                state.TRADE_LOCK.release()
        else:
            # Another game held the lock the whole time: we never looked, so nothing was decided.
            logging.error(f"Could not get the trade lock for {game['game_id']} in "
                          f"{state.SETTINGS.TRADE_LOCK_TIMEOUT_SECONDS}s.")
            records.decision(game, "skip", "trade_lock_timeout" + (f":retry{attempt}" if attempt else ""), dry_run)
            status = "transient"
        if status == "transient":
            retry_queued = _schedule_retry(scheduler, client, portfolio, high_water,
                                           game, dry_run, attempt)
            if not retry_queued:
                records.decision(game, "skip", "retries_exhausted", dry_run)
                records.event("ERROR", "retries_exhausted",
                       f"{game['game_id']}: skipped after {attempt + 1} attempt(s)")
    finally:
        if not dry_run and not retry_queued:
            _safe_mark_fired(game['game_id'])


def _client_order_id(game_id, ticker):
    return f"nba-{game_id}-{ticker}"


def _pre_game_body(client, portfolio, high_water, scheduler, game, dry_run, attempt=0):
    home_tri = game['home_team']
    away_tri = game['away_team']
    tip_off_utc = game['tip_off_utc']
    ctx = {}

    def skip(reason):
        """Record the skip. Returns "transient" if we could not read something (retryable)."""
        records.decision(game, "skip", reason + (f":retry{attempt}" if attempt else ""), dry_run, **ctx)
        return "transient" if reason in TRANSIENT_SKIP_REASONS else "skipped"

    logging.info(f"Pre-game job firing: {away_tri} @ {home_tri}"
                 f"{' [DRY RUN]' if dry_run else ''}")

    # --- Kill switch: operator-requested stop, checked before anything else ---
    source = killswitch.kill_switch_source(dry_run)
    if source is not None:
        if source == "local":
            logging.warning(f"KILL SWITCH ({state.SETTINGS.KILL_SWITCH_FILE}) present -- no new orders.")
        elif source == "remote_unverified":
            logging.warning("KILL SWITCH (remote pause channel not verified yet; live orders are refused "
                            "until one control read succeeds) -- no new orders.")
        else:
            logging.warning("KILL SWITCH (remote pause requested from the dashboard) -- no new orders.")
        return skip("kill_switch")

    balance_cents = client.get_balance()
    if balance_cents is None:
        logging.error("Balance fetch failed; cannot size order. Skipping.")
        records.event("ERROR", "balance_fetch_failed", f"{game['game_id']}")
        return skip("balance_fetch_failed")
    ctx["balance_cents"] = balance_cents

    # Sync local lots with what Kalshi actually holds (settled positions drop out, positions we
    # had no record of are adopted). If we can't verify exposure we don't trade live.
    positions, unknown_cost = {}, []
    if not dry_run:
        try:
            positions, _dropped, _adopted = orders.sync_positions(client, portfolio, scheduler=scheduler)
        except Exception as e:
            logging.error(f"Position reconcile failed ({e}); cannot verify exposure. Skipping.")
            records.event("ERROR", "reconcile_failed", str(e))
            return skip("reconcile_failed")

    # --- Circuit breaker on EQUITY (cash + capital at risk), so cash locked in open positions
    # is not mistaken for a loss. Live: exposure comes from Kalshi's own position data, with local
    # lots only for orders Kalshi doesn't show yet (resting). Dry run holds nothing. ---
    if dry_run:
        open_cost = portfolio.open_cost_cents()
    else:
        open_cost, unknown_cost = portfolio.exposure_cents(positions)
        if unknown_cost:
            records.event("WARNING", "equity_degraded",
                   f"Kalshi gave no cost for {unknown_cost}; not recording a new drawdown peak")
    equity_cents = balance_cents + open_cost
    if not unknown_cost:
        high_water.update(equity_cents, False)
    ctx["equity_cents"] = equity_cents
    records.equity_snapshot(balance_cents, open_cost, equity_cents, high_water)
    dd_pct = high_water.drawdown_pct(equity_cents)
    if high_water.is_circuit_broken(equity_cents, state.SETTINGS.MAX_DRAWDOWN_PCT):
        logging.warning(
            f"CIRCUIT BREAKER: drawdown {dd_pct:.1f}% exceeds "
            f"{state.SETTINGS.MAX_DRAWDOWN_PCT}% — halting new bets."
        )
        records.event("CRITICAL", "circuit_breaker", f"drawdown {dd_pct:.1f}% >= {state.SETTINGS.MAX_DRAWDOWN_PCT}%")
        return skip(f"circuit_breaker:{dd_pct:.1f}%")
    if dd_pct > 0:
        logging.info(f"Current drawdown {dd_pct:.1f}% (under {state.SETTINGS.MAX_DRAWDOWN_PCT}% limit).")

    # Find both team tickers in open Kalshi markets
    markets = client.fetch_nba_markets()
    ticker_map = {
        m['ticker'].split('-')[-1]: m['ticker']
        for m in markets
        if m['ticker'].split('-')[-1] in [home_tri, away_tri]
    }

    if home_tri not in ticker_map or away_tri not in ticker_map:
        logging.warning(f"Could not find Kalshi markets for {away_tri} @ {home_tri}. Skipping.")
        return skip("markets_not_found")

    home_ticker = ticker_map[home_tri]
    away_ticker = ticker_map[away_tri]

    home_book = client.get_orderbook(home_ticker)
    away_book = client.get_orderbook(away_ticker)

    favorite_tri = strategy.identify_favorite(home_tri, away_tri, home_book, away_book)
    if not favorite_tri:
        logging.warning(f"No orderbook data for {away_tri} @ {home_tri}. Cannot identify favorite.")
        return skip("no_orderbook_data")

    favorite_ticker = ticker_map[favorite_tri]
    ctx["ticker"] = favorite_ticker
    favorite_book = home_book if favorite_tri == home_tri else away_book

    ask_price = strategy.get_implied_ask(favorite_book)
    if ask_price is None:
        logging.warning(f"No ask price available for {favorite_ticker}. Skipping.")
        return skip("no_ask_price")
    ctx["ask_cents"] = ask_price

    if not strategy.should_buy(ask_price, state.SETTINGS.FAVORITE_PRICE_MIN, state.SETTINGS.FAVORITE_PRICE_MAX):
        logging.info(
            f"{favorite_ticker} ask {ask_price}¢ outside band "
            f"[{state.SETTINGS.FAVORITE_PRICE_MIN}, {state.SETTINGS.FAVORITE_PRICE_MAX}]. Skipping."
        )
        return skip(f"outside_band:{ask_price}")

    if portfolio.has_position(favorite_ticker):
        logging.info(f"Already have position in {favorite_ticker}. Skipping.")
        return skip("already_have_position")

    limit_price = strategy.compute_limit_price(
        ask_cents=ask_price,
        buffer_cents=state.SETTINGS.LIMIT_PRICE_BUFFER_CENTS,
        cap_cents=state.SETTINGS.FAVORITE_PRICE_MAX,
    )

    # Defence in depth: never send an order priced outside the configured band, whatever
    # the buffer/cap arithmetic above produced.
    if limit_price is None or not (state.SETTINGS.FAVORITE_PRICE_MIN <= limit_price <= state.SETTINGS.FAVORITE_PRICE_MAX):
        logging.error(f"Limit price {limit_price} outside band "
                      f"[{state.SETTINGS.FAVORITE_PRICE_MIN}, {state.SETTINGS.FAVORITE_PRICE_MAX}]; refusing to order.")
        return skip("limit_outside_band")

    # --- Dynamic sizing: fraction of equity, capped by cash and total exposure ---
    shares = sizing.compute_shares_to_buy(
        balance_cents=equity_cents,
        ask_cents=ask_price,
        fraction=state.SETTINGS.BANKROLL_FRACTION,
    )
    sized = shares
    ctx["limit_price"] = limit_price          # recorded even on skips: a paper trade uses it
    shares = sizing.cap_shares(
        shares, limit_price, balance_cents, equity_cents, open_cost, state.SETTINGS.MAX_EXPOSURE_PCT,
    )
    if shares < sized:
        logging.info(f"Capped {sized} -> {shares} shares (cash ${balance_cents/100:,.2f}, "
                     f"open cost ${open_cost/100:,.2f}, exposure cap {state.SETTINGS.MAX_EXPOSURE_PCT}%).")
    if shares <= 0:
        logging.warning(
            f"Sized to {shares} shares for {favorite_ticker} "
            f"(equity ${equity_cents/100:,.2f}, ask {ask_price}¢, "
            f"fraction {state.SETTINGS.BANKROLL_FRACTION:.0%}). Skipping."
        )
        # In the band but nothing to buy: unfunded account vs. capped by cash/exposure.
        return skip("in_band_unfunded" if sized <= 0 else "in_band_capped_to_zero")

    # expiration_ts in unix seconds — order auto-cancels at tip-off if unfilled
    clean_time = tip_off_utc.replace('Z', '+00:00')
    tip_off_dt = datetime.fromisoformat(clean_time)
    expiration_ts = int(tip_off_dt.timestamp())

    logging.info(
        f"BUY SIGNAL: {favorite_ticker} | Ask {ask_price}¢ | "
        f"Sizing {state.SETTINGS.BANKROLL_FRACTION:.0%} of ${equity_cents/100:,.2f} equity = "
        f"{shares} shares @ limit {limit_price}¢"
    )

    ctx.update(shares=shares, limit_price=limit_price)
    decision_id = records.decision(game, "buy", "in_band", dry_run, **ctx)

    if dry_run:
        logging.info(
            f"[DRY RUN] Would place order: {favorite_ticker} | {shares} shares "
            f"@ {limit_price}¢. No order sent."
        )
        return

    client_order_id = _client_order_id(game['game_id'], favorite_ticker)

    # Write-ahead: the intent is on disk BEFORE the order leaves the building. If we crash or time
    # out after the POST, the 'submitting' row is the evidence that an order may exist.
    order_pk, created = None, True
    if state.LEDGER is not None:
        try:
            order_pk, created = state.LEDGER.begin_order(decision_id, favorite_ticker, client_order_id,
                                                   shares, limit_price)
        except Exception:
            # A broken ledger must not block trading; the fixed client_order_id (Kalshi rejects a
            # duplicate) and the position check still stand between us and a double buy.
            logging.warning("Ledger write-ahead unavailable; relying on client_order_id.", exc_info=True)
    if not created:
        row = state.LEDGER.get_order_row(order_pk)
        if row is not None and row["outcome"] in ("submitting", "unconfirmed"):
            # An earlier evaluation sent (or may have sent) this order and never learned the
            # outcome. Ask Kalshi. NEVER send it again.
            logging.critical(f"Order {client_order_id} was in flight when we lost track of it; "
                             f"resolving with Kalshi instead of re-sending.")
            records.event("CRITICAL", "order_in_flight", client_order_id)
            orders.resolve_order(client, portfolio, scheduler, order_pk, "startup")
            return "ordered"
        logging.critical(f"Order for {client_order_id} already recorded; not placing another.")
        records.event("CRITICAL", "order_already_recorded", client_order_id)
        return "skipped"

    def _outcome(outcome):
        if order_pk is not None:
            try:
                state.LEDGER.set_order_outcome(order_pk, outcome)
            except Exception:
                logging.exception("ledger order outcome write failed")

    # Re-check the kill switch IMMEDIATELY before the POST: a pause (or a lost control channel) that
    # arrived during this evaluation must stop this order. The write-ahead row, if any, moves to a
    # terminal non-sent outcome ('failed') so nothing is left 'submitting' for reconcile to chase.
    if killswitch.kill_switch_active():
        logging.warning(f"KILL SWITCH became active before the order for {favorite_ticker} was sent -- "
                        f"order NOT placed.")
        _outcome("failed")
        records.event("WARNING", "order_blocked_by_kill_switch", f"{favorite_ticker}: pause arrived mid-evaluation")
        records.decision(game, "skip", "kill_switch", dry_run, **ctx)
        return "skipped"

    order = client.place_limit_order(
        ticker=favorite_ticker,
        count=shares,
        price=limit_price,
        action="buy",
        expiration_ts=expiration_ts,
        client_order_id=client_order_id,
    )

    if order == "INSUFFICIENT_FUNDS":
        logging.warning("INSUFFICIENT FUNDS. Cannot place order.")
        _outcome("insufficient_funds")
        records.event("WARNING", "insufficient_funds", favorite_ticker)
        return "ordered"

    if order == "LOCATION_ATTESTATION":
        _outcome("blocked_location")
        records.event("CRITICAL", "location_attestation",
               "Kalshi rejected the order: re-verify location in the Kalshi app/website")
        return "ordered"

    if isinstance(order, dict) and order.get('order_id'):
        if order_pk is not None:
            try:
                state.LEDGER.mark_placed(order_pk, order['order_id'], status=order.get('status'))
            except ValueError:
                # The row already moved on (e.g. a lookup raced us and wrote not_found): Kalshi's
                # reply is the truth, so apply it.
                try:
                    state.LEDGER.apply_order_state(order_pk, order['order_id'], order.get('status'), None, None, "response")
                except Exception:
                    logging.exception("ledger could not record the placed order")
            except Exception:
                logging.exception("ledger mark_placed failed")
        portfolio.add_position(favorite_ticker, limit_price, shares)
        logging.info(
            f"Order placed: {favorite_ticker} | {shares} shares @ {limit_price}¢ | "
            f"Expires at tip-off"
        )
        orders.schedule_fill_check(scheduler, client, portfolio, favorite_ticker, order['order_id'],
                             shares, tip_off_dt)
        return "ordered"

    # Anything else (timeout, connection error, malformed reply, HTTP 409 duplicate): the order MAY
    # exist. Do not guess and do not re-send: ask Kalshi.
    duplicate = order == "DUPLICATE_ORDER"
    logging.critical(f"Order outcome UNKNOWN for {favorite_ticker} ({'duplicate' if duplicate else 'no usable reply'}); "
                     f"asking Kalshi whether it landed.")
    _outcome("unconfirmed")
    records.event("CRITICAL", "duplicate_order" if duplicate else "order_failed",
           f"{favorite_ticker}: outcome unknown, resolving with Kalshi (see trade_bot.log for the server response)")
    if order_pk is not None:
        if not duplicate and state.SETTINGS.ORDER_LOOKUP_DELAY_SECONDS > 0:
            # A POST that timed out on our side may still be processing on Kalshi's: let it settle
            # before the first lookup (a miss now is provisional anyway; see orders.resolve_order).
            time.sleep(state.SETTINGS.ORDER_LOOKUP_DELAY_SECONDS)
        orders.resolve_order(client, portfolio, scheduler, order_pk, "lookup")
    else:
        orders.reconcile_ambiguous_order(client, portfolio, favorite_ticker, shares, limit_price)
    return "ordered"
