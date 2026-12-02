"""Bot -> ledger integration (the Ledger unit tests are in trader.ledger.tests)."""

from __future__ import annotations

import pytest

from trader.engine import orders, settlement, state
from trader.engine.tests.fakes import use_settings
from trader.engine.tests.test_cycle import FakeClient, _run, env  # noqa: F401  (fixtures)
from trader.ledger.tests.test_ledger import _rows, led  # noqa: F401  (led is a fixture)


@pytest.fixture()
def ledger(led, monkeypatch):
    monkeypatch.setattr(state, "LEDGER", led)
    return led


def test_skip_reasons_are_recorded(env, ledger, monkeypatch):  # noqa: F811
    use_settings(monkeypatch, FAVORITE_PRICE_MIN=80)      # ask 70 -> outside band
    use_settings(monkeypatch, FAVORITE_PRICE_MAX=99)
    _run(env, FakeClient(), dry_run=False)
    rows = _rows(ledger, "decisions")
    assert len(rows) == 1 and rows[0]["action"] == "skip"
    assert rows[0]["reason"] == "outside_band:70" and rows[0]["ask_cents"] == 70
    assert rows[0]["band_min"] == 80 and rows[0]["dry_run"] == 0
    assert _rows(ledger, "orders") == []


def test_kill_switch_skip_recorded(env, ledger, tmp_path):  # noqa: F811
    (tmp_path / "STOP_TRADING").write_text("")
    _run(env, FakeClient(), dry_run=False)
    assert _rows(ledger, "decisions")[0]["reason"] == "kill_switch"


def test_live_buy_records_decision_and_order(env, ledger):  # noqa: F811
    _run(env, FakeClient(), dry_run=False)
    d, o = _rows(ledger, "decisions"), _rows(ledger, "orders")
    assert d[0]["action"] == "buy" and d[0]["shares"] == o[0]["count"]
    assert o[0]["outcome"] == "placed" and o[0]["order_id"] == "oid-1"
    assert o[0]["decision_id"] == d[0]["id"]
    assert _rows(ledger, "snapshots")[0]["equity_cents"] == 100_000


def test_dry_run_records_decision_but_no_order(env, ledger):  # noqa: F811
    _run(env, FakeClient(), dry_run=True)
    d = _rows(ledger, "decisions")
    assert d[0]["action"] == "buy" and d[0]["dry_run"] == 1
    assert _rows(ledger, "orders") == []


def test_failed_and_insufficient_orders_recorded(env, ledger):  # noqa: F811
    _run(env, FakeClient(order_result="INSUFFICIENT_FUNDS"), dry_run=False)
    assert _rows(ledger, "orders")[0]["outcome"] == "insufficient_funds"
    assert any(e["kind"] == "insufficient_funds" for e in _rows(ledger, "events"))


def test_ledger_write_failure_never_blocks_trading(env, monkeypatch):  # noqa: F811
    class Broken:
        def __getattr__(self, name):
            raise RuntimeError("disk full")
    monkeypatch.setattr(state, "LEDGER", Broken())
    client = FakeClient()
    _run(env, client, dry_run=False)
    assert len(client.order_calls) == 1


def test_confirm_fill_updates_ledger_and_settlement_uses_kalshi_fills(env, ledger):  # noqa: F811
    from trader.engine.tests.fakes import KalshiReadsMixin, order_dict
    _run(env, FakeClient(), dry_run=False)
    count = _rows(ledger, "orders")[0]["count"]

    class C(KalshiReadsMixin):
        positions = [{"ticker": "KXNBA-G1-BOS", "position_fp": str(count)}]
        orders = {"oid-1": order_dict("oid-1", ticker="KXNBA-G1-BOS", status="executed",
                                      filled=count, avg_fill_cents=71)}
        # Kalshi's real fills: a better price than the 71c limit, and a real fee.
        fills = [{"fill_id": "f1", "order_id": "oid-1", "ticker": "KXNBA-G1-BOS", "count": count,
                  "price_cents": 70, "side": "yes", "action": "buy", "fee_cents": 12, "ts": None}]

        def get_market(self, ticker):
            return {"result": "yes"}

    orders.confirm_fill_job(C(), env["portfolio"], "KXNBA-G1-BOS", "oid-1", count)
    assert _rows(ledger, "orders")[0]["filled"] == count
    assert settlement.settle_open_orders(C()) == 1
    s = _rows(ledger, "settlements")[0]
    assert s["result"] == "yes" and s["filled"] == count and s["source"] == "kalshi_fills"
    assert s["pnl_cents"] == count * (100 - 70) - 12            # ACTUAL price and fee, not the limit
    assert s["avg_entry_cents"] == 70
    assert settlement.settle_open_orders(C()) == 0                    # idempotent


def test_settlement_waits_for_unresolved_market(env, ledger):  # noqa: F811
    from trader.engine.tests.fakes import KalshiReadsMixin
    _run(env, FakeClient(), dry_run=False)

    class C(KalshiReadsMixin):
        def get_market(self, ticker):
            return {"result": ""}

    assert settlement.settle_open_orders(C()) == 0
    assert _rows(ledger, "settlements") == []


def test_settlement_never_books_an_unconfirmed_zero_fill_as_a_non_trade(env, ledger):  # noqa: F811
    """No fills stored and the order reads filled=0 with status 'executed': that is a parse gap, not
    an unfilled order. Settling it would erase a real trade from the PnL, so it must wait."""
    from trader.engine.tests.fakes import KalshiReadsMixin, order_dict
    _run(env, FakeClient(), dry_run=False)

    class C(KalshiReadsMixin):
        orders = {"oid-1": order_dict("oid-1", status="executed", filled=0)}

        def get_market(self, ticker):
            return {"result": "yes"}

    assert settlement.settle_open_orders(C()) == 0
    assert _rows(ledger, "settlements") == []


def test_settlement_books_a_confirmed_unfilled_order_as_zero(env, ledger):  # noqa: F811
    from trader.engine.tests.fakes import KalshiReadsMixin, order_dict
    _run(env, FakeClient(), dry_run=False)

    class C(KalshiReadsMixin):
        orders = {"oid-1": order_dict("oid-1", status="canceled", filled=0)}

        def get_market(self, ticker):
            return {"result": "yes"}

    assert settlement.settle_open_orders(C()) == 1
    s = _rows(ledger, "settlements")[0]
    assert s["filled"] == 0 and s["pnl_cents"] == 0


def test_unfunded_in_band_skip_row_carries_limit_price(env, ledger, monkeypatch):  # noqa: F811
    use_settings(monkeypatch, FAVORITE_PRICE_MIN=60)
    client = FakeClient()
    client.get_balance = lambda: 9
    _run(env, client, dry_run=True)
    row = dict(ledger.conn.execute("SELECT * FROM decisions").fetchone())
    assert row["reason"] == "in_band_unfunded" and row["limit_price"] == 71 and row["ask_cents"] == 70


def test_settle_paper_trades_end_to_end(env, ledger, monkeypatch):  # noqa: F811
    use_settings(monkeypatch, FAVORITE_PRICE_MIN=60)
    client = FakeClient()
    client.get_balance = lambda: 9
    _run(env, client, dry_run=True)

    class Market:
        result = ""

        def get_market(self, ticker):
            return {"result": self.result}

    m = Market()
    assert settlement.settle_paper_trades(m) == 0                               # game not over yet
    m.result = "yes"
    assert settlement.settle_paper_trades(m) == 1
    row = dict(ledger.conn.execute("SELECT * FROM paper_trades").fetchone())
    assert row["entry_cents"] == 71 and row["result"] == "yes" and row["pnl_cents"] > 0
    assert settlement.settle_paper_trades(m) == 0                               # idempotent
