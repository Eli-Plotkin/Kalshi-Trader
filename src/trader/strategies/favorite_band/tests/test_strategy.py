"""Tests for trader.strategies.favorite_band.strategy — the pure trading-decision functions."""

from __future__ import annotations

import pytest

from trader.strategies.favorite_band.strategy import (
    compute_limit_price,
    get_implied_ask,
    identify_favorite,
    should_buy,
)


# ----------------------------------------------------------------------------
# get_implied_ask
# ----------------------------------------------------------------------------


class TestGetImpliedAsk:
    def test_normal_orderbook(self):
        # Best NO bid 0.10 → implied YES ask = 100 - 10 = 90¢.
        book = {"no_dollars": [["0.05", 100], ["0.10", 200]]}
        assert get_implied_ask(book) == 90

    def test_empty_orderbook_returns_none(self):
        assert get_implied_ask({}) is None
        assert get_implied_ask(None) is None

    def test_missing_no_bids_returns_none(self):
        assert get_implied_ask({"no_dollars": []}) is None

    def test_malformed_bid_returns_none(self):
        assert get_implied_ask({"no_dollars": [["bad", 100]]}) is None


# ----------------------------------------------------------------------------
# identify_favorite
# ----------------------------------------------------------------------------


class TestIdentifyFavorite:
    def _book(self, no_bid_dollars):
        return {"no_dollars": [[str(no_bid_dollars), 100]]}

    def test_home_with_higher_ask_wins(self):
        # Home implied ask = 100 - 5 = 95¢; away = 100 - 30 = 70¢.
        result = identify_favorite("HOM", "AWY", self._book(0.05), self._book(0.30))
        assert result == "HOM"

    def test_away_with_higher_ask_wins(self):
        result = identify_favorite("HOM", "AWY", self._book(0.30), self._book(0.05))
        assert result == "AWY"

    def test_ties_break_to_home(self):
        result = identify_favorite("HOM", "AWY", self._book(0.10), self._book(0.10))
        assert result == "HOM"

    def test_both_books_missing_returns_none(self):
        assert identify_favorite("HOM", "AWY", None, None) is None

    def test_only_away_book_picks_away(self):
        # Even if home book is None, if away has data, use away.
        result = identify_favorite("HOM", "AWY", None, self._book(0.10))
        assert result == "AWY"


# ----------------------------------------------------------------------------
# should_buy
# ----------------------------------------------------------------------------


class TestShouldBuy:
    def test_within_band_inclusive(self):
        assert should_buy(95, 90, 99)
        assert should_buy(90, 90, 99)   # lower boundary
        assert should_buy(99, 90, 99)   # upper boundary

    def test_outside_band(self):
        assert not should_buy(89, 90, 99)
        assert not should_buy(100, 90, 99)

    def test_none_ask_returns_false(self):
        assert not should_buy(None, 90, 99)


# ----------------------------------------------------------------------------
# compute_limit_price
# ----------------------------------------------------------------------------


class TestComputeLimitPrice:
    def test_buffer_added_under_cap(self):
        # Ask 92¢ + 1¢ buffer = 93¢, well under 99¢ cap.
        assert compute_limit_price(ask_cents=92, buffer_cents=1, cap_cents=99) == 93

    def test_cap_respected(self):
        # Ask 99¢ + 1¢ would be 100, but cap is 99.
        assert compute_limit_price(ask_cents=99, buffer_cents=1, cap_cents=99) == 99

    def test_zero_buffer_uses_ask_directly(self):
        assert compute_limit_price(ask_cents=92, buffer_cents=0, cap_cents=99) == 92

    def test_none_ask_returns_none(self):
        assert compute_limit_price(None, 1, 99) is None

    def test_zero_ask_returns_none(self):
        assert compute_limit_price(0, 1, 99) is None

    def test_high_buffer_clamped_to_cap(self):
        # Ask 95¢ + 10¢ buffer = 105, clamped to 99.
        assert compute_limit_price(95, 10, 99) == 99
