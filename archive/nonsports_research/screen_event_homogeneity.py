"""Screen candidate series for NBA-like structure: many recurring, near-identical events.

A market is worth studying only if its events look like repeated copies of one
another, so that a handful of unusual events cannot manufacture an edge. For
each series this reports, from market metadata only (no candles, small downloads):

  events          settled events (live + historical endpoints)
  span / gaps     first-to-last close, and the longest gap between events
  mkts/event      mean markets per event and its coefficient of variation
  vol skew        biggest event's volume over the median event's, and the
                  share of total volume held by the top 5% of events

and flags each criterion. Thresholds are constants below so they are explicit.

Run:
  python misprice_discovery/screen_event_homogeneity.py
  python misprice_discovery/screen_event_homogeneity.py --series KXINX,KXWTI
"""

from __future__ import annotations

import argparse
import time

import numpy as np
import pandas as pd
import requests

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
PAGE = 1000
MAX_PAGES = 120

MIN_EVENTS = 150
MAX_GAP_DAYS = 14          # longest quiet stretch between events
MAX_MKTS_CV = 0.35         # markets-per-event variation
MAX_VOL_SKEW = 15.0        # max event volume / median event volume
MAX_TOP5_SHARE = 0.30      # share of total volume in the top 5% of events

# Fixed-format, recurring candidates only. One-offs (speeches, elections, awards) are deliberately absent.
CANDIDATES = [
    "KXINX", "KXNASDAQ100", "KXWTI", "KXEURUSD", "KXUSDJPY", "KXTNOTED", "KXTNOTEW",
    "KXAPRPOTUS", "KX538APPROVE", "KXJOBLESSCLAIMS", "KXTSAW", "KXTRUMPAPPROVE",
    "KXNETFLIXRANKSHOW", "KXNETFLIXRANKMOVIE", "KXSPOTIFYD", "KXTOPSONG",
]


def get_json(path: str, params: dict):
    for attempt in range(6):
        try:
            resp = requests.get(f"{BASE_URL}{path}", params=params, timeout=60)
            if resp.status_code == 200:
                return resp.json()
        except requests.RequestException:
            pass
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"request failed: {path} {params.get('series_ticker')}")


def fetch_markets(series: str) -> pd.DataFrame:
    rows = {}
    for path, extra in (("/markets", {"status": "settled"}), ("/historical/markets", {})):
        cursor = None
        for _ in range(MAX_PAGES):
            params = {"series_ticker": series, "limit": PAGE, **extra}
            if cursor:
                params["cursor"] = cursor
            data = get_json(path, params)
            batch = data.get("markets", [])
            for m in batch:
                rows[m["ticker"]] = {"event": m["event_ticker"], "close": m.get("close_time"),
                                     "volume": float(m.get("volume_fp") or 0)}
            cursor = data.get("cursor")
            if not cursor or not batch:
                break
            time.sleep(0.25)
    return pd.DataFrame(rows.values())


def summarize(markets: pd.DataFrame) -> dict:
    """Homogeneity metrics for one series. `markets` has columns event, close, volume."""
    if markets.empty:
        return {"events": 0}
    m = markets.copy()
    m["close"] = pd.to_datetime(m["close"], utc=True, format="ISO8601", errors="coerce")
    ev = m.groupby("event").agg(close=("close", "min"), n=("event", "size"), volume=("volume", "sum")).sort_values("close")
    gaps = ev["close"].diff().dt.total_seconds().div(86400).dropna()
    vol = ev["volume"]
    top_n = max(1, int(np.ceil(0.05 * len(ev))))
    return {
        "events": len(ev), "markets": len(m),
        "first": ev["close"].min().date(), "last": ev["close"].max().date(),
        "span_years": round((ev["close"].max() - ev["close"].min()).days / 365.25, 2),
        "median_gap_d": round(float(gaps.median()), 1) if len(gaps) else None,
        "max_gap_d": round(float(gaps.max()), 1) if len(gaps) else None,
        "mkts_per_event": round(float(ev["n"].mean()), 1),
        "mkts_cv": round(float(ev["n"].std(ddof=0) / ev["n"].mean()), 2),
        "vol_median": round(float(vol.median())),
        "vol_skew": round(float(vol.max() / vol.median()), 1) if vol.median() > 0 else None,
        "top5_share": round(float(vol.nlargest(top_n).sum() / vol.sum()), 2) if vol.sum() > 0 else None,
    }


def flags(s: dict) -> dict:
    if not s.get("events"):
        return {}
    return {
        "enough_events": s["events"] >= MIN_EVENTS,
        "steady_cadence": s["max_gap_d"] is not None and s["max_gap_d"] <= MAX_GAP_DAYS,
        "same_shape": s["mkts_cv"] <= MAX_MKTS_CV,
        "no_whale_events": (s["vol_skew"] is not None and s["vol_skew"] <= MAX_VOL_SKEW
                            and s["top5_share"] is not None and s["top5_share"] <= MAX_TOP5_SHARE),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--series", help="comma list (default: the built-in recurring candidates)")
    parser.add_argument("--out", default="reports/event_homogeneity.csv")
    args = parser.parse_args()
    series = [s.strip() for s in args.series.split(",")] if args.series else CANDIDATES

    rows = []
    for s in series:
        stats = summarize(fetch_markets(s))
        f = flags(stats)
        rows.append({"series": s, **stats, **f, "passes_all": bool(f) and all(f.values())})
        print(f"  screened {s}: {stats.get('events', 0)} events", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(args.out, index=False)
    cols = ["series", "events", "span_years", "median_gap_d", "max_gap_d", "mkts_per_event", "mkts_cv",
            "vol_median", "vol_skew", "top5_share", "passes_all"]
    print("\n" + df[[c for c in cols if c in df]].to_string(index=False))
    fails = df[~df["passes_all"].fillna(False)]
    for _, r in fails.iterrows():
        why = [k for k in ("enough_events", "steady_cadence", "same_shape", "no_whale_events") if r.get(k) is False]
        print(f"  {r['series']:20} fails: {', '.join(why) if why else 'no settled events'}")


if __name__ == "__main__":
    main()
