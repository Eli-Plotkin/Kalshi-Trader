"""Non-sports extension of the favorite-pricing research dataset.

The NBA/multisport builders anchor each snapshot on a game start time pulled
from a sports schedule API. Non-sports markets need no external join: Kalshi
gives every market a close time, so the anchor here is "N hours before close".

For every settled market in a configured series we pull 1-minute candles once
and record the quote (YES ask / YES bid, carried forward from the last candle)
at several lags before close. Both sides stay in the row: the NO ask is
100 - YES bid, so the analysis can pick whichever side is the favorite.

Rows are raw on purpose (no PnL, no fees). Fees depend on each series'
fee_multiplier and are applied in the analysis step.

Output: kalshi_nonsports_research_dataset.csv (one row per market x lag).
Re-running resumes: markets already present in the CSV are skipped.

Run:
  python misprice_discovery/build_nonsports_research_dataset.py --families weather
  python misprice_discovery/build_nonsports_research_dataset.py --series KXHIGHNY --since 2026-09-01 --limit-markets 200
"""

from __future__ import annotations

import argparse
import csv
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
DATASET_FILENAME = "kalshi_nonsports_research_dataset.csv"
REQUEST_TIMEOUT_SECONDS = 30
MAX_RETRIES = 5
MARKET_PAGE_SIZE = 1000
MAX_CANDLE_WORKERS = 4
# Extra candle history before the earliest snapshot, so a quote that has not
# changed for a while can still be carried forward into the snapshot.
CANDLE_LOOKBACK_BUFFER_HOURS = 12
VOLUME_WINDOW_MINUTES = 60
OUTAGE_PROBE_SECONDS = 30
OUTAGE_MAX_WAIT_SECONDS = 2 * 3600

FIELDNAMES = [
    "Family",
    "Series_Ticker",
    "Event_Ticker",
    "Market_Ticker",
    "Strike_Type",
    "Floor_Strike",
    "Cap_Strike",
    "Open_UTC",
    "Close_UTC",
    "Lag_Hours",
    "Snapshot_UTC",
    "Yes_Ask_Cents",
    "Yes_Bid_Cents",
    "Quote_Age_Min",
    "Vol_Prior_60m",
    "Market_Total_Volume",
    "Result",
    "Yes_Won",
]

DEFAULT_LAGS_HOURS = (0.25, 1.0, 3.0, 6.0, 12.0, 24.0)
HOURLY_LAGS_HOURS = (0.25, 0.5, 1.0)


@dataclass(frozen=True)
class SeriesConfig:
    ticker: str
    family: str
    lags_hours: tuple = DEFAULT_LAGS_HOURS
    lookback_days: Optional[int] = None  # None = all available history
    event_stride: int = 1  # keep every Nth event (by close time) to bound request volume


SERIES = [
    # Daily high temperature, longest-history cities.
    SeriesConfig("KXHIGHNY", "weather"),
    SeriesConfig("KXHIGHCHI", "weather"),
    SeriesConfig("KXHIGHMIA", "weather"),
    SeriesConfig("KXHIGHAUS", "weather"),
    # Index / commodity daily ranges.
    SeriesConfig("KXINX", "index"),
    SeriesConfig("KXNASDAQ100", "index"),
    SeriesConfig("KXWTI", "index"),
    # AAA gas price direction.
    SeriesConfig("KXAAAGASD", "gas"),
    SeriesConfig("KXAAAGASW", "gas"),
    # Crypto hourly above/below: ~170 strikes per event, so bound it hard. This is
    # the control family (heavily competed), not where we expect the edge.
    SeriesConfig("KXBTCD", "crypto", HOURLY_LAGS_HOURS, lookback_days=60, event_stride=4),
    SeriesConfig("KXETHD", "crypto", HOURLY_LAGS_HOURS, lookback_days=60, event_stride=4),
]
SERIES_BY_TICKER = {s.ticker: s for s in SERIES}

_thread_local = threading.local()


def get_session():
    if not hasattr(_thread_local, "session"):
        _thread_local.session = requests.Session()
    return _thread_local.session


# ----------------------------------------------------------------------------
# Pure helpers (unit-tested)
# ----------------------------------------------------------------------------


def parse_ts(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def price_cents(side: Optional[dict], field: str) -> Optional[int]:
    """Read a candle price as integer cents.

    Live candles name the field `close_dollars`, historical candles `close`;
    both hold a dollar string like "0.0500". Missing/blank/null -> None.
    """
    if not side:
        return None
    raw = side.get(f"{field}_dollars")
    if raw is None:
        raw = side.get(field)
    if raw in (None, ""):
        return None
    try:
        return int(round(float(raw) * 100))
    except (TypeError, ValueError):
        return None


def candle_volume(candle: dict) -> float:
    raw = candle.get("volume_fp")
    if raw is None:
        raw = candle.get("volume")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def snapshot_quote(candles: list, snapshot_ts: int):
    """Last known (yes_ask, yes_bid, age_minutes) at or before `snapshot_ts`.

    Candles are sparse (only periods with activity), so the quote is carried
    forward from the most recent candle that has both sides. Returns None when
    no such candle exists.
    """
    for candle in reversed(candles):
        end_ts = candle.get("end_period_ts", 0)
        if end_ts > snapshot_ts:
            continue
        ask = price_cents(candle.get("yes_ask"), "close")
        bid = price_cents(candle.get("yes_bid"), "close")
        if ask is None or bid is None:
            continue
        return ask, bid, (snapshot_ts - end_ts) / 60.0
    return None


def volume_before(candles: list, snapshot_ts: int, window_minutes: int = VOLUME_WINDOW_MINUTES) -> float:
    start_ts = snapshot_ts - window_minutes * 60
    return sum(
        candle_volume(c)
        for c in candles
        if start_ts < c.get("end_period_ts", 0) <= snapshot_ts
    )


def build_rows_for_market(market: dict, cfg: SeriesConfig, candles: list) -> list:
    """One row per lag at which the market was open and had a usable quote."""
    result = (market.get("result") or "").lower()
    if result not in ("yes", "no"):
        return []
    close = parse_ts(market.get("close_time"))
    if close is None:
        return []
    opened = parse_ts(market.get("open_time"))

    rows = []
    for lag in cfg.lags_hours:
        snapshot = close - timedelta(hours=lag)
        if opened is not None and snapshot < opened:
            continue
        snapshot_ts = int(snapshot.timestamp())
        quote = snapshot_quote(candles, snapshot_ts)
        if quote is None:
            continue
        ask, bid, age = quote
        rows.append({
            "Family": cfg.family,
            "Series_Ticker": cfg.ticker,
            "Event_Ticker": market.get("event_ticker"),
            "Market_Ticker": market.get("ticker"),
            "Strike_Type": market.get("strike_type"),
            "Floor_Strike": market.get("floor_strike"),
            "Cap_Strike": market.get("cap_strike"),
            "Open_UTC": market.get("open_time"),
            "Close_UTC": market.get("close_time"),
            "Lag_Hours": lag,
            "Snapshot_UTC": snapshot.isoformat(),
            "Yes_Ask_Cents": ask,
            "Yes_Bid_Cents": bid,
            "Quote_Age_Min": round(age, 1),
            "Vol_Prior_60m": round(volume_before(candles, snapshot_ts), 2),
            "Market_Total_Volume": market.get("volume_fp"),
            "Result": result,
            "Yes_Won": 1 if result == "yes" else 0,
        })
    return rows


def select_events(markets: list, stride: int) -> list:
    """Keep every `stride`-th event (ordered by close time) and all its markets."""
    if stride <= 1:
        return markets
    close_by_event = {}
    for m in markets:
        event = m.get("event_ticker")
        close_by_event[event] = min(close_by_event.get(event, "9"), m.get("close_time") or "9")
    ordered = sorted(close_by_event, key=lambda e: (close_by_event[e], e))
    keep = set(ordered[::stride])
    return [m for m in markets if m.get("event_ticker") in keep]


def load_done_markets(path: str) -> set:
    if not os.path.exists(path):
        return set()
    with open(path, newline="") as f:
        return {row["Market_Ticker"] for row in csv.DictReader(f) if row.get("Market_Ticker")}


# ----------------------------------------------------------------------------
# Kalshi fetching
# ----------------------------------------------------------------------------


class FetchError(Exception):
    """A request failed for a reason other than 'this resource does not exist'."""


_outage_lock = threading.Lock()


def get_json(url: str, params: Optional[dict] = None):
    """GET with backoff on 429/5xx and network errors.

    Returns parsed JSON, or None for a genuine 404. Raises FetchError when retries
    are exhausted or the status is not retryable, so a failure is never mistaken
    for "no data".
    """
    last_problem = "no attempt made"
    for attempt in range(MAX_RETRIES):
        try:
            resp = get_session().get(url, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 404:
                return None
            last_problem = f"HTTP {resp.status_code}"
            if resp.status_code not in (429, 500, 502, 503, 504):
                print(f"HTTP {resp.status_code} for {url}")
                raise FetchError(f"{last_problem} for {url}")
        except requests.RequestException as exc:
            last_problem = type(exc).__name__
            print(f"Request error for {url}: {exc}")
        time.sleep(2 * (attempt + 1))
    raise FetchError(f"{last_problem} after {MAX_RETRIES} attempts for {url}")


def api_reachable() -> bool:
    try:
        resp = get_session().get(f"{BASE_URL}/historical/cutoff", timeout=10)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def wait_for_api(max_wait_seconds: float = OUTAGE_MAX_WAIT_SECONDS) -> bool:
    """Block until Kalshi answers again; False if it never does within the limit.

    One thread probes at a time (the others queue on the lock and find the API
    already back), so an outage pauses the whole pull instead of failing markets.
    """
    with _outage_lock:
        deadline = time.time() + max_wait_seconds
        announced = False
        while True:
            if api_reachable():
                if announced:
                    print("  API reachable again; resuming.")
                return True
            if time.time() >= deadline:
                return False
            if not announced:
                print(f"  API unreachable; waiting up to {max_wait_seconds / 60:.0f} min for it to return...")
                announced = True
            time.sleep(OUTAGE_PROBE_SECONDS)


def get_json_resilient(url: str, params: Optional[dict] = None):
    """get_json, but ride out an outage: wait for the API, then try once more."""
    try:
        return get_json(url, params)
    except FetchError:
        if not wait_for_api():
            raise
        return get_json(url, params)


def list_series_markets(series_ticker: str, since: Optional[datetime]) -> list:
    """Settled markets for a series, from both the live and historical endpoints.

    The historical endpoint ignores close-time filters and returns newest-first,
    so we page backwards and stop once a whole page is older than `since`.
    """
    found = {}
    sources = (
        ("live", f"{BASE_URL}/markets", {"status": "settled"}),
        ("historical", f"{BASE_URL}/historical/markets", {}),
    )
    for source, url, extra in sources:
        cursor = None
        while True:
            params = {"series_ticker": series_ticker, "limit": MARKET_PAGE_SIZE, **extra}
            if cursor:
                params["cursor"] = cursor
            data = get_json_resilient(url, params)  # raises FetchError: a failed listing must not look empty
            if data is None:
                break  # genuine 404: this endpoint has nothing for the series
            batch = data.get("markets", [])
            for m in batch:
                close = parse_ts(m.get("close_time"))
                if close is None or (since is not None and close < since):
                    continue
                m = dict(m)
                m["_source"] = source
                found[m["ticker"]] = m
            cursor = data.get("cursor")
            oldest_in_batch = min((parse_ts(m.get("close_time")) for m in batch if m.get("close_time")),
                                  default=None)
            print(f"  {series_ticker} {source}: page={len(batch)} kept_total={len(found)} "
                  f"oldest={oldest_in_batch.date() if oldest_in_batch else None}")
            if not cursor or not batch:
                break
            if since is not None and oldest_in_batch is not None and oldest_in_batch < since:
                break  # newest-first ordering: everything further back is older still
            time.sleep(0.3)
    return list(found.values())


def fetch_candles(market: dict, series_ticker: str, start_ts: int, end_ts: int) -> Optional[list]:
    """1-minute candles for one market. None means the fetch failed (distinct from [] = no trading)."""
    ticker = market["ticker"]
    live_url = f"{BASE_URL}/series/{series_ticker}/markets/{ticker}/candlesticks"
    hist_url = f"{BASE_URL}/historical/markets/{ticker}/candlesticks"
    urls = [hist_url, live_url] if market.get("_source") == "historical" else [live_url, hist_url]
    params = {"period_interval": 1, "start_ts": start_ts, "end_ts": end_ts}
    for url in urls:
        try:
            data = get_json_resilient(url, params)
        except FetchError:
            return None
        if data is not None:
            candles = data.get("candlesticks", [])
            candles.sort(key=lambda c: c.get("end_period_ts", 0))
            return candles
    return None


def process_market(market: dict, cfg: SeriesConfig):
    close = parse_ts(market["close_time"])
    start = close - timedelta(hours=max(cfg.lags_hours) + CANDLE_LOOKBACK_BUFFER_HOURS)
    opened = parse_ts(market.get("open_time"))
    if opened is not None and opened > start:
        start = opened
    candles = fetch_candles(market, cfg.ticker, int(start.timestamp()), int(close.timestamp()))
    if candles is None:
        return market["ticker"], None
    return market["ticker"], build_rows_for_market(market, cfg, candles)


# ----------------------------------------------------------------------------
# Driver
# ----------------------------------------------------------------------------


def append_rows(path: str, rows: list):
    if not rows:
        return
    write_header = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if write_header:
            writer.writeheader()
        writer.writerows({k: "" if v is None else v for k, v in row.items()} for row in rows)


def effective_since(cfg: SeriesConfig, cli_since: Optional[datetime]) -> Optional[datetime]:
    candidates = []
    if cli_since is not None:
        candidates.append(cli_since)
    if cfg.lookback_days is not None:
        candidates.append(datetime.now(timezone.utc) - timedelta(days=cfg.lookback_days))
    return max(candidates) if candidates else None


def run_series(cfg: SeriesConfig, args, done: set):
    since = effective_since(cfg, args.since)
    print(f"\n== {cfg.ticker} ({cfg.family}) since={since.date() if since else 'all'} stride={cfg.event_stride}")
    try:
        markets = list_series_markets(cfg.ticker, since)
    except FetchError as exc:
        # No "done." line on purpose: the report's completeness check must see this series as unfinished.
        print(f"  {cfg.ticker}: FAILED to list markets ({exc}); series skipped, re-run to retry")
        return False
    markets = select_events(markets, cfg.event_stride)
    todo = [m for m in markets if m["ticker"] not in done]
    already_done = len(markets) - len(todo)
    todo.sort(key=lambda m: m["close_time"], reverse=True)  # newest first
    if args.limit_markets:
        todo = todo[: args.limit_markets]
    print(f"  {len(markets)} markets after selection, {already_done} already in CSV, {len(todo)} to fetch")

    written = failed = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(process_market, m, cfg) for m in todo]
        for i, fut in enumerate(as_completed(futures), 1):
            ticker, rows = fut.result()
            if rows is None:
                failed += 1  # not marked done, so a re-run retries it
            else:
                append_rows(args.out, rows)
                written += len(rows)
            if i % 500 == 0:
                print(f"  {cfg.ticker}: {i}/{len(todo)} markets, {written} rows, {failed} failed")
    print(f"  {cfg.ticker}: done. {written} rows written, {failed} markets failed (re-run to retry)")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--families", help="comma list: weather,index,gas,crypto")
    parser.add_argument("--series", help="comma list of series tickers (overrides --families)")
    parser.add_argument("--since", help="only markets closing on/after YYYY-MM-DD")
    parser.add_argument("--limit-markets", type=int, default=0, help="cap markets per series (smoke tests)")
    parser.add_argument("--workers", type=int, default=MAX_CANDLE_WORKERS)
    parser.add_argument("--out", default=DATASET_FILENAME)
    args = parser.parse_args()
    args.since = (
        datetime.strptime(args.since, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.since else None
    )

    if args.series:
        wanted = [t.strip() for t in args.series.split(",")]
        unknown = [t for t in wanted if t not in SERIES_BY_TICKER]
        if unknown:
            raise SystemExit(f"Series not in SERIES config: {unknown}")
        configs = [SERIES_BY_TICKER[t] for t in wanted]
    elif args.families:
        families = {f.strip() for f in args.families.split(",")}
        configs = [s for s in SERIES if s.family in families]
    else:
        configs = SERIES

    done = load_done_markets(args.out)
    print(f"Output: {args.out} ({len(done)} markets already present)")
    skipped = [cfg.ticker for cfg in configs if not run_series(cfg, args, done)]
    if skipped:
        print(f"\nSeries NOT completed (listing failed): {', '.join(skipped)}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
