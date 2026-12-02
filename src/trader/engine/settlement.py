"""Settlement: mirror Kalshi's fills into the ledger, write realized PnL for orders whose market has
resolved, and settle dry-run decisions as one-contract paper trades.
"""
import logging
from datetime import datetime, timezone, timedelta


from trader.engine import orders, records, state


FILL_SYNC_LOOKBACK_DAYS = 7


SETTLE_STUCK_HOURS = 24              # an order still unsettleable after this long raises an alert
_SETTLE_STUCK_REPORTED = set()       # order ids already reported as stuck (one alert per order per run)
_DUP_REPORTED = set()                # tickers already reported as double-booked


def settle_paper_trades(client):
    """Settle in-band DRY-RUN decisions as one-contract paper trades.

    This measures the live edge (actual results vs the win rate the pre-game price
    implied) without any money at risk. Assumes a fill at the limit price, which a
    real resting order might not get.
    """
    if state.LEDGER is None:
        return 0
    done = 0
    for row in state.LEDGER.unsettled_paper_candidates():
        try:
            market = client.get_market(row["ticker"])
            result = (market or {}).get("result")
            if result not in ("yes", "no"):
                continue
            pnl = state.LEDGER.record_paper_trade(row["id"], row["ticker"], row["entry_cents"], result)
            logging.info(f"PAPER SETTLED {row['ticker']}: {result.upper()} won @ {row['entry_cents']}c, pnl {pnl}c")
            done += 1
        except Exception:
            logging.exception(f"paper settlement failed for decision {row['id']}")
    return done


def sync_fills(client, adopt=True):
    """Mirror Kalshi's fills into the ledger (idempotent) and attribute fills of orders the ledger
    has no order_id for.

    A fill whose order_id the ledger doesn't know is attributed, in this order, to: (1) an unresolved
    row for the same ticker (the order we lost track of), (2) a position-adopted row that has no
    order_id yet, and only then (3) a NEW adopted row (`adopt=False` skips this: a dry run must not
    book trades into the ledger). Every route ends with ONE ledger row per trade.
    """
    if state.LEDGER is None:
        return 0
    since = datetime.now(timezone.utc) - timedelta(days=FILL_SYNC_LOOKBACK_DAYS)
    fills = client.list_fills(min_ts=since)
    inserted = state.LEDGER.upsert_fills(fills)

    unresolved = state.LEDGER.unresolved_orders_by_ticker()
    by_order = {}
    for f in fills:
        oid, ticker = f.get("order_id"), f.get("ticker") or ""
        if oid and ticker.startswith(orders.NBA_SERIES_PREFIX):
            by_order.setdefault(oid, []).append(f)
    for oid, fs in by_order.items():
        if state.LEDGER.order_by_order_id(oid) is not None:
            continue
        ticker = fs[0]["ticker"]
        total = sum(f["count"] for f in fs)
        if total <= 0:
            continue
        avg = sum(f["count"] * f["price_cents"] for f in fs) / total

        pending = unresolved.get(ticker)
        if pending:                                         # (1) the order we lost track of
            state.LEDGER.apply_order_state(pending[0]["id"], oid, None, total, avg, "lookup")
            unresolved[ticker] = pending[1:]
            records.event("WARNING", "order_attributed_from_fills",
                   f"{ticker}: fills under order {oid} belong to an order that was unconfirmed")
            continue
        bare = [r for r in state.LEDGER.open_orders() if r["ticker"] == ticker and not r["order_id"]]
        if bare:                                            # (2) position-adopted, id now known
            if state.LEDGER.attach_order_id(bare[0]["id"], oid):
                continue
        if not adopt:
            continue
        state.LEDGER.adopt_order(ticker, oid, total, avg, limit_price=round(avg))   # (3) genuinely new
        records.event("ERROR", "order_adopted_from_fills",
               f"{ticker}: Kalshi filled {total} contracts under order {oid} that the ledger had no "
               f"record of; adopted so it settles")
    return inserted


def _note_unsettleable(row, why):
    """Waiting is fine for a while. An order that stays unsettleable must become visible."""
    key = row["id"]
    ts = orders.parse_utc(row["ts"])
    old_enough = ts is not None and (datetime.now(timezone.utc) - ts) > timedelta(hours=SETTLE_STUCK_HOURS)
    if old_enough and key not in _SETTLE_STUCK_REPORTED:
        _SETTLE_STUCK_REPORTED.add(key)
        records.event("ERROR", "settlement_stuck",
               f"{row['ticker']} order {row['order_id'] or row['client_order_id']}: cannot settle ({why}) "
               f"{SETTLE_STUCK_HOURS}h+ after it was placed; check it on Kalshi")


def settle_open_orders(client, adopt=True):
    """Write realized PnL, from Kalshi's actual fills, for orders whose market has resolved.

    Never books from a possibly partial picture: if the fill sync failed this cycle, or the stored
    fills add up to fewer contracts than the order says it filled, it waits. Never settles an order
    as 'unfilled' unless Kalshi says it ended unfilled. Never settles when the ledger shows two open
    rows for one ticker (a double-booked trade needs a human, not a second settlement).
    """
    if state.LEDGER is None:
        return 0
    sync_ok = True
    try:
        sync_fills(client, adopt=adopt)
    except Exception as e:
        sync_ok = False
        logging.error(f"Fill sync failed ({e}); not settling this cycle.")
        records.event("WARNING", "fill_sync_failed", str(e))
    open_rows = state.LEDGER.open_orders()
    per_ticker = {}
    for r in open_rows:
        per_ticker[r["ticker"]] = per_ticker.get(r["ticker"], 0) + 1
    done = 0
    for row in open_rows:
        try:
            if per_ticker[row["ticker"]] > 1:
                if row["ticker"] not in _DUP_REPORTED:
                    _DUP_REPORTED.add(row["ticker"])
                    records.event("ERROR", "duplicate_ledger_rows",
                           f"{row['ticker']} has {per_ticker[row['ticker']]} open ledger rows for one trade; "
                           f"not settling any of them until this is fixed by hand")
                continue
            market = client.get_market(row["ticker"])
            result = (market or {}).get("result")
            if result not in ("yes", "no"):
                continue
            if not sync_ok:
                continue                      # never settle from a fill set we could not refresh
            oid = row["order_id"] if row["order_id"] and not str(row["order_id"]).startswith("adopted:") else None
            od = client.get_order(oid) if oid else None
            fills = state.LEDGER.fills_for_order(oid) if oid else []
            if fills:
                stored = sum(f["count"] for f in fills)
                if od is not None and (od.get("filled") or 0) > stored:
                    why = f"fills stored for {stored} contracts but Kalshi says {od.get('filled')} filled"
                    logging.warning(f"{row['ticker']}: {why}; waiting for the rest.")
                    _note_unsettleable(row, why)
                    continue
            else:
                # No stored fills. Learn the fill count from the order itself, but never settle as
                # 'unfilled' unless Kalshi says it ended unfilled: a missing field parses as 0 and
                # would erase a real trade from the PnL.
                if od is not None:
                    state.LEDGER.apply_order_state(row["id"], oid, od.get("status"), od.get("filled"),
                                             od.get("avg_fill_cents"), "lookup")
                    row = state.LEDGER.get_order_row(row["id"])
                ended_unfilled = (row["status"] or "").lower() in ("canceled", "cancelled", "expired")
                if (row["filled"] or 0) == 0 and not ended_unfilled:
                    why = "no fills stored and the order is not confirmed unfilled"
                    logging.warning(f"{row['ticker']} resolved but order {oid}: {why}; waiting.")
                    _note_unsettleable(row, why)
                    continue
            try:
                pnl = state.LEDGER.record_settlement_from_fills(row["id"], result)
            except ValueError as e:           # e.g. a fill side we cannot interpret
                logging.error(f"Cannot settle {row['ticker']}: {e}")
                records.event("ERROR", "settlement_unsupported_fill", f"{row['ticker']}: {e}")
                continue
            logging.info(f"SETTLED {row['ticker']}: {result.upper()} won, pnl {pnl}c "
                         f"({'fills' if fills else 'computed fallback'})")
            done += 1
        except Exception:
            logging.exception(f"settlement check failed for order {row['id']}")
    return done
