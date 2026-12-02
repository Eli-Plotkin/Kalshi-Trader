"""Unit tests for trader.core.fees."""
from __future__ import annotations

from trader.core.fees import kalshi_fee_cents, settlement_pnl_cents


def test_fee_matches_kalshi_formula_and_rounds_up():
    assert kalshi_fee_cents(100, 50) == 175           # 0.07*100*.25 = $1.75
    assert kalshi_fee_cents(1, 93) == 1               # 0.0046 -> ceil 1c
    assert kalshi_fee_cents(0, 93) == 0


def test_settlement_pnl_win_and_loss():
    pnl, fee = settlement_pnl_cents(10, 93, yes_won=True)
    assert fee == kalshi_fee_cents(10, 93) and pnl == 10 * 7 - fee
    pnl, fee = settlement_pnl_cents(10, 93, yes_won=False)
    assert pnl == -930 - fee
