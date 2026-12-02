"""Kalshi fee and settlement PnL math, in integer cents."""
from __future__ import annotations

import math


def kalshi_fee_cents(count, price_cents):
    """Total taker fee in whole cents: ceil(0.07 * count * p * (1-p)), p in dollars."""
    p = price_cents / 100.0
    return math.ceil(100.0 * 0.07 * count * p * (1 - p) - 1e-9)


def settlement_pnl_cents(filled, price_cents, yes_won):
    """Realized PnL (cents) of buying `filled` YES contracts at `price_cents`."""
    fee = kalshi_fee_cents(filled, price_cents)
    gross = filled * (100 - price_cents) if yes_won else -filled * price_cents
    return gross - fee, fee
