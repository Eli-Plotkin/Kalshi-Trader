"""Order sizing for the NBA price-segment bot.

Pure functions only: how many shares a bankroll fraction buys, and the cash and exposure caps.
"""
import math


def compute_shares_to_buy(balance_cents, ask_cents, fraction):
    """Translate a bankroll fraction into an integer share count.

    bankroll_at_risk_cents = balance_cents * fraction
    shares = floor(bankroll_at_risk_cents / ask_cents)

    Returns 0 (skip the trade) when:
      - balance_cents <= 0 (no cash)
      - ask_cents <= 0 (degenerate price, can't divide)
      - fraction <= 0
      - The math rounds down to fewer than 1 share

    The Kalshi quote unit is one whole contract — we never fractional.
    """
    if balance_cents is None or balance_cents <= 0:
        return 0
    if ask_cents is None or ask_cents <= 0:
        return 0
    if fraction is None or fraction <= 0:
        return 0
    dollars_at_risk = balance_cents * fraction
    return max(int(math.floor(dollars_at_risk / ask_cents)), 0)


def cap_shares(shares, limit_cents, cash_cents, equity_cents, open_cost_cents, max_exposure_pct):
    """Limit an order so it is affordable and keeps total exposure under the cap.

    - never spend more than available cash (shares * limit <= cash)
    - never let open cost + this order exceed max_exposure_pct of equity

    Returns the reduced share count (0 means skip).
    """
    if shares <= 0 or limit_cents is None or limit_cents <= 0:
        return 0
    by_cash = int(cash_cents // limit_cents)
    headroom = equity_cents * max_exposure_pct / 100.0 - open_cost_cents
    by_exposure = int(max(headroom, 0) // limit_cents)
    return max(min(shares, by_cash, by_exposure), 0)
