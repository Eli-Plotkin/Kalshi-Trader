"""Step 1 of the non-sports edge search: screen Kalshi series for the three
properties we need before any price analysis is worth doing.

  1) frequently recurring   -> settled events per year
  2) lots of historical data -> first/last event date, span in days
  3) liquid enough to trade  -> series volume per settled event

Only series outside the Sports category with a daily-or-faster cadence are
considered. Events (one record per event) are paged rather than markets, so
the cost is a few hundred cheap requests, not millions.

Output: screen_series.csv (gitignored) plus a ranked table on stdout.

Run:
  python misprice_discovery/screen_series.py
  python misprice_discovery/screen_series.py --min-volume 200000 --max-pages 80
"""

from __future__ import annotations

import argparse
import csv
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import requests

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
FREQUENCIES = ("fifteen_min", "hourly", "daily", "weekly")
EVENTS_PAGE_SIZE = 200
REQUEST_TIMEOUT_SECONDS = 20
MAX_WORKERS = 4
MAX_RETRIES = 5

OUT_FIELDS = [
    "series_ticker",
    "category",
    "frequency",
    "title",
    "volume",
    "events_counted",
    "truncated",
    "first_event",
    "last_event",
    "span_days",
    "events_per_year",
    "volume_per_event",
    "fee_type",
    "fee_multiplier",
]


def get_json(session, path, params):
    """GET with backoff on 429/5xx. Returns parsed JSON or None after retries."""
    for attempt in range(MAX_RETRIES):
        try:
            resp = session.get(
                f"{BASE_URL}{path}", params=params, timeout=REQUEST_TIMEOUT_SECONDS
            )
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code not in (429, 500, 502, 503, 504):
                return None
        except requests.RequestException:
            pass
        time.sleep(1.5 * (attempt + 1))
    return None


def list_candidate_series(session, min_volume):
    data = get_json(session, "/series", {"include_volume": "true"})
    if not data:
        raise SystemExit("Could not fetch the series list.")
    out = []
    for s in data.get("series", []):
        if s.get("category") == "Sports" or s.get("frequency") not in FREQUENCIES:
            continue
        if float(s.get("volume_fp") or 0) < min_volume:
            continue
        out.append(s)
    return out


def parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def screen_one(series, max_pages):
    """Page settled events for a series; return one summary row."""
    session = requests.Session()
    ticker = series["ticker"]
    dates = []
    cursor = None
    truncated = False
    for page in range(max_pages):
        params = {"series_ticker": ticker, "status": "settled", "limit": EVENTS_PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        data = get_json(session, "/events", params)
        if not data:
            truncated = True
            break
        for ev in data.get("events", []):
            ts = parse_ts(ev.get("strike_date"))
            if ts:
                dates.append(ts)
        cursor = data.get("cursor")
        if not cursor:
            break
    else:
        truncated = True  # hit max_pages with more still available

    volume = float(series.get("volume_fp") or 0)
    row = {
        "series_ticker": ticker,
        "category": series.get("category"),
        "frequency": series.get("frequency"),
        "title": (series.get("title") or "")[:70],
        "volume": int(volume),
        "events_counted": len(dates),
        "truncated": truncated,
        "first_event": "",
        "last_event": "",
        "span_days": 0,
        "events_per_year": 0,
        "volume_per_event": 0,
        "fee_type": series.get("fee_type"),
        "fee_multiplier": series.get("fee_multiplier"),
    }
    if dates:
        first, last = min(dates), max(dates)
        span = max((last - first).days, 1)
        row.update(
            first_event=first.date().isoformat(),
            last_event=last.date().isoformat(),
            span_days=span,
            events_per_year=round(len(dates) / span * 365),
        )
        # Series volume is lifetime; dividing by a truncated event count overstates it.
        if not truncated:
            row["volume_per_event"] = int(volume / len(dates))
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--min-volume", type=float, default=1_000_000)
    parser.add_argument("--max-pages", type=int, default=60,
                        help="Event pages per series (200 events/page); more is marked truncated.")
    parser.add_argument("--out", default="screen_series.csv")
    args = parser.parse_args()

    session = requests.Session()
    candidates = list_candidate_series(session, args.min_volume)
    print(f"Screening {len(candidates)} non-sports series (volume >= {args.min_volume:,.0f})...")

    rows = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(screen_one, s, args.max_pages): s["ticker"] for s in candidates}
        for i, fut in enumerate(as_completed(futures), 1):
            rows.append(fut.result())
            if i % 25 == 0:
                print(f"  {i}/{len(candidates)}")

    rows.sort(key=lambda r: (-r["events_per_year"], -r["span_days"]))
    with open(args.out, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    print(f"\nWrote {len(rows)} rows to {args.out}\n")
    print(f"{'series':<20}{'freq':<12}{'ev/yr':>8}{'span_d':>8}{'vol/event':>12}  first_event  title")
    for r in rows[:50]:
        flag = "+" if r["truncated"] else " "
        print(
            f"{r['series_ticker']:<20}{r['frequency']:<12}{r['events_per_year']:>8}"
            f"{r['span_days']:>8}{r['volume_per_event']:>12}{flag} {r['first_event']}  {r['title']}"
        )


if __name__ == "__main__":
    main()
