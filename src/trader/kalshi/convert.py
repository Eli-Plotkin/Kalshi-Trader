"""Pure conversions of Kalshi JSON into plain dicts with integer cents and whole contracts."""
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

# ----------------------------------------------------------------------------
# Tolerant parsers for the reconciliation read endpoints.
#
# Kalshi is mid-migration from integer-cent / integer-count fields (`yes_price`,
# `fill_count`, `market_exposure`, ...) to fixed-point strings (`*_dollars`,
# `*_fp`). Every parser prefers the new name, falls back to the legacy one, and
# returns None for anything missing or unparseable. Money is parsed with Decimal
# (never float) and rounded half-up to whole cents.
# ----------------------------------------------------------------------------


def _dec(value):
    """Decimal from an int / numeric string / float; None if absent or unparseable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _round_int(d):
    return None if d is None else int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _first(d, *keys):
    """First present (non-None) value among `keys` of dict d."""
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


def _cents_from_dollars(value):
    """Fixed-point dollar string ("0.9300") -> integer cents (93)."""
    d = _dec(value)
    return None if d is None else _round_int(d * 100)


def _cents_dec(d, dollars_key, legacy_key):
    """Unrounded cents as Decimal: `<x>_dollars` field preferred, else legacy cents."""
    v = _dec(d.get(dollars_key)) if dollars_key else None
    if v is not None:
        return v * 100
    return _dec(d.get(legacy_key)) if legacy_key else None


def _cents(d, dollars_key, legacy_key):
    return _round_int(_cents_dec(d, dollars_key, legacy_key))


def _count(d, fp_key, legacy_key):
    """Contract count: `<x>_fp` string preferred, else legacy int. Rounded to whole contracts."""
    v = _dec(d.get(fp_key))
    if v is None and legacy_key:
        v = _dec(d.get(legacy_key))
    return _round_int(v)


def _lower(value):
    return str(value).strip().lower() if value not in (None, "") else None


def _ts_str(value):
    return None if value in (None, "") else str(value)


def _unix_ts(value):
    """min_ts argument -> int unix seconds (accepts int/float/numeric str/datetime)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return int(value.timestamp())
    return int(float(value))


def _yes_price_cents(d):
    """YES-leg price in cents from yes_price_dollars / yes_price, else 100 - no price."""
    yes = _cents(d, "yes_price_dollars", "yes_price")
    if yes is not None:
        return yes
    no = _cents(d, "no_price_dollars", "no_price")
    return None if no is None else 100 - no


def normalize_order(o):
    """Kalshi order object -> contract dict (see docs/design-g4-reconciliation.md s4).

    `avg_fill_cents` is total fill cost / filled contracts, in cents (float, 4 dp).
    The bot only buys YES, where that equals the YES-leg price; `side` is included so a
    caller can tell if it ever sees a NO order.
    """
    filled = _count(o, "fill_count_fp", "fill_count")
    remaining = _count(o, "remaining_count_fp", "remaining_count")
    cost = None
    for dk, lk in (("taker_fill_cost_dollars", "taker_fill_cost"),
                   ("maker_fill_cost_dollars", "maker_fill_cost")):
        part = _cents_dec(o, dk, lk)
        if part is not None:
            cost = part if cost is None else cost + part
    avg = None
    if cost is not None and filled:
        avg = round(float(cost / filled), 4)
    return {
        "order_id": _first(o, "order_id", "id"),
        "client_order_id": o.get("client_order_id") or None,
        "ticker": o.get("ticker"),
        "status": _lower(o.get("status")),
        "filled": filled if filled is not None else 0,
        "remaining": remaining,
        "limit_cents": _yes_price_cents(o),
        "avg_fill_cents": avg,
        "created_time": _ts_str(o.get("created_time")),
        "expiration_time": _ts_str(o.get("expiration_time")),
        "side": _lower(_first(o, "outcome_side", "side")),
    }


def normalize_fill(f):
    return {
        "fill_id": _first(f, "fill_id", "trade_id"),
        "order_id": f.get("order_id") or None,
        "ticker": _first(f, "ticker", "market_ticker"),
        "count": _count(f, "count_fp", "count") or 0,
        "price_cents": _yes_price_cents(f),
        "side": _lower(_first(f, "outcome_side", "side")),
        "action": _lower(f.get("action")),          # deprecated by Kalshi; None once removed
        "fee_cents": _cents_from_dollars(f.get("fee_cost")),
        "fee_dollars": None if _dec(f.get("fee_cost")) is None else str(_dec(f.get("fee_cost"))),
        "ts": _ts_str(_first(f, "created_time", "ts")),
    }


def normalize_position(p):
    pos = _count(p, "position_fp", "position")
    return {
        "ticker": p.get("ticker"),
        "position": pos if pos is not None else 0,
        "exposure_cents": _cents(p, "market_exposure_dollars", "market_exposure"),
        "realized_pnl_cents": _cents(p, "realized_pnl_dollars", "realized_pnl"),
        "fees_paid_cents": _cents(p, "fees_paid_dollars", "fees_paid"),
    }


def normalize_settlement(s):
    result = _lower(s.get("market_result"))
    return {
        "ticker": s.get("ticker"),
        "result": result if result in ("yes", "no") else None,
        "yes_count": _count(s, "yes_count_fp", "yes_count") or 0,
        "no_count": _count(s, "no_count_fp", "no_count") or 0,
        "revenue_cents": _cents(s, "revenue_dollars", "revenue"),
        "settled_ts": _ts_str(_first(s, "settled_time", "settled_ts")),
        "fee_cents": _cents_from_dollars(s.get("fee_cost")),
        "yes_total_cost_cents": _cents(s, "yes_total_cost_dollars", "yes_total_cost"),
        "no_total_cost_cents": _cents(s, "no_total_cost_dollars", "no_total_cost"),
    }
