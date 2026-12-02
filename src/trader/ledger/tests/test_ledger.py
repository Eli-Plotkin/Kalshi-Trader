"""Ledger unit tests: orders, settlements, decisions and paper trades."""

from __future__ import annotations

import pytest

from trader.ledger.write import Ledger
from trader.core.fees import kalshi_fee_cents


@pytest.fixture()
def led(tmp_path):
    led = Ledger(str(tmp_path / "l.sqlite"))
    yield led
    led.close()


def _rows(led, table):
    return [dict(r) for r in led.conn.execute(f"SELECT * FROM {table}")]


def test_unsettled_orders_excludes_settled_and_rejected(led):
    d = led.record_decision(game_id="g", action="buy", reason="in_band", dry_run=False)
    a = led.record_order(decision_id=d, ticker="T1", client_order_id="c1", order_id="o1",
                         count=5, limit_price=92, outcome="placed")
    led.record_order(decision_id=d, ticker="T2", client_order_id="c2", order_id=None,
                     count=5, limit_price=92, outcome="insufficient_funds")
    assert [r["id"] for r in led.unsettled_orders()] == [a]
    led.record_settlement(a, "yes", 5, 92)
    assert led.unsettled_orders() == []


def test_decision_action_is_constrained(led):
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        led.record_decision(game_id="g", action="maybe", reason="x", dry_run=True)


# --- paper trades ---------------------------------------------------------


def _dry_decision(led, game, reason="in_band_unfunded", ticker="T1", ask=93, limit=93, dry=True, action="skip"):
    return led.record_decision(game_id=game, action=action, reason=reason, dry_run=dry,
                               ticker=ticker, ask_cents=ask, limit_price=limit)


def test_paper_candidates_only_in_band_dry_run_decisions(led):
    ok = _dry_decision(led, "g1")
    _dry_decision(led, "g2", reason="outside_band:80")                 # not in band
    _dry_decision(led, "g3", dry=False)                                # real-money mode
    _dry_decision(led, "g4", ticker=None)                              # nothing to settle
    buy = _dry_decision(led, "g5", reason="in_band", action="buy")     # funded dry-run buy
    assert sorted(r["id"] for r in led.unsettled_paper_candidates()) == sorted([ok, buy])


def test_paper_candidates_dedupe_by_game_and_skip_settled(led):
    first = _dry_decision(led, "g1")
    _dry_decision(led, "g1")                                           # restart re-evaluated the game
    assert [r["id"] for r in led.unsettled_paper_candidates()] == [first]
    led.record_paper_trade(first, "T1", 93, "yes")
    assert led.unsettled_paper_candidates() == []


def test_paper_entry_falls_back_to_ask_when_no_limit_price(led):
    _dry_decision(led, "g1", ask=94, limit=None)
    assert led.unsettled_paper_candidates()[0]["entry_cents"] == 94


def test_record_paper_trade_pnl_is_one_contract(led):
    d = _dry_decision(led, "g1")
    assert led.record_paper_trade(d, "T1", 93, "yes") == 7 - kalshi_fee_cents(1, 93)
    d2 = _dry_decision(led, "g2", ticker="T2")
    assert led.record_paper_trade(d2, "T2", 93, "no") == -93 - kalshi_fee_cents(1, 93)
