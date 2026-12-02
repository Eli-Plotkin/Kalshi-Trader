"""Tests for trader.engine.sizing: share count from a bankroll fraction, and the cash and exposure caps."""

from __future__ import annotations

from trader.engine.sizing import compute_shares_to_buy


# ----------------------------------------------------------------------------
# compute_shares_to_buy — the new dynamic sizing
# ----------------------------------------------------------------------------


class TestComputeSharesToBuy:
    def test_normal_case_floors_to_integer(self):
        # $100 balance, 10% fraction, 92¢ ask → $10 at risk → 10¢00 cents → 10/92 = 10.86 → 10 shares.
        # Actually: balance_cents=10000, fraction=0.10 → 1000 cents at risk.
        # 1000 / 92 = 10.86 → floor = 10 shares.
        shares = compute_shares_to_buy(balance_cents=10_000, ask_cents=92, fraction=0.10)
        assert shares == 10

    def test_larger_bankroll_buys_more_shares(self):
        small = compute_shares_to_buy(10_000, 92, 0.10)
        large = compute_shares_to_buy(100_000, 92, 0.10)
        assert large > small
        assert large == 108  # 10000 / 92 = 108.69 → 108

    def test_smaller_fraction_buys_fewer_shares(self):
        ten_pct = compute_shares_to_buy(100_000, 92, 0.10)
        one_pct = compute_shares_to_buy(100_000, 92, 0.01)
        assert one_pct < ten_pct
        assert one_pct == 10  # 1000 / 92 = 10.86 → 10

    def test_zero_balance_returns_zero(self):
        assert compute_shares_to_buy(0, 92, 0.10) == 0
        assert compute_shares_to_buy(None, 92, 0.10) == 0

    def test_negative_balance_returns_zero(self):
        assert compute_shares_to_buy(-100, 92, 0.10) == 0

    def test_zero_ask_returns_zero(self):
        # Defensive against degenerate orderbooks.
        assert compute_shares_to_buy(10_000, 0, 0.10) == 0
        assert compute_shares_to_buy(10_000, None, 0.10) == 0

    def test_zero_fraction_returns_zero(self):
        assert compute_shares_to_buy(10_000, 92, 0) == 0

    def test_insufficient_funds_for_one_share(self):
        # $0.50 balance can't afford a single 92¢ share.
        assert compute_shares_to_buy(50, 92, 1.0) == 0

    def test_fraction_one_uses_all_bankroll(self):
        # 100% bet at 50¢ entry: 10000/50 = 200 shares.
        assert compute_shares_to_buy(10_000, 50, 1.0) == 200


# --- cap_shares ---

from trader.engine.sizing import cap_shares


def test_cap_shares_limited_by_cash():
    assert cap_shares(500, 90, cash_cents=9_000, equity_cents=1_000_000,
                      open_cost_cents=0, max_exposure_pct=100) == 100


def test_cap_shares_limited_by_exposure_headroom():
    # equity $1000, cap 30% = $300, $200 already open -> $100 headroom / 90c = 111
    assert cap_shares(500, 90, cash_cents=100_000, equity_cents=100_000,
                      open_cost_cents=20_000, max_exposure_pct=30) == 111


def test_cap_shares_zero_when_over_cap_or_bad_input():
    assert cap_shares(50, 90, 100_000, 100_000, 40_000, 30) == 0
    assert cap_shares(0, 90, 100_000, 100_000, 0, 30) == 0
    assert cap_shares(50, None, 100_000, 100_000, 0, 30) == 0


def test_cap_shares_unchanged_when_within_limits():
    assert cap_shares(10, 90, 100_000, 100_000, 0, 30) == 10
