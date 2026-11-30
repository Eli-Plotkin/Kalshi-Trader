"""Tests for build_nonsports_research_dataset.

Covers the pure layer: candle field-format handling (live `*_dollars` vs
historical bare names), quote carry-forward over sparse candles, the
market-open guard, and event-stride selection. HTTP fetchers are not exercised.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone

from build_nonsports_research_dataset import (
    FIELDNAMES,
    SeriesConfig,
    append_rows,
    build_rows_for_market,
    load_done_markets,
    price_cents,
    select_events,
    snapshot_quote,
    volume_before,
)

CLOSE = datetime(2026, 10, 3, 5, 0, tzinfo=timezone.utc)
CFG = SeriesConfig("KXTEST", "weather", lags_hours=(1.0, 6.0))


def ts(dt):
    return int(dt.timestamp())


def candle(end, ask, bid, volume="1.00", live=True):
    suffix = "_dollars" if live else ""
    return {
        "end_period_ts": ts(end),
        "yes_ask": {f"close{suffix}": ask},
        "yes_bid": {f"close{suffix}": bid},
        "volume_fp" if live else "volume": volume,
    }


def market(**overrides):
    base = {
        "ticker": "KXTEST-26OCT02-T81",
        "event_ticker": "KXTEST-26OCT02",
        "close_time": CLOSE.isoformat().replace("+00:00", "Z"),
        "open_time": (CLOSE - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
        "result": "no",
        "volume_fp": "123.00",
    }
    base.update(overrides)
    return base


# --- price_cents ------------------------------------------------------------


def test_price_cents_reads_live_and_historical_names():
    assert price_cents({"close_dollars": "0.0500"}, "close") == 5
    assert price_cents({"close": "0.9300"}, "close") == 93


def test_price_cents_missing_blank_and_garbage_are_none():
    assert price_cents(None, "close") is None
    assert price_cents({"close": None}, "close") is None
    assert price_cents({"close_dollars": ""}, "close") is None
    assert price_cents({"close": "n/a"}, "close") is None


# --- snapshot_quote ----------------------------------------------------------


def test_snapshot_carries_forward_last_candle_before_snapshot():
    candles = [
        candle(CLOSE - timedelta(hours=8), "0.9000", "0.8800"),
        candle(CLOSE - timedelta(hours=5, minutes=30), "0.9200", "0.9000"),
        candle(CLOSE - timedelta(minutes=30), "0.9900", "0.9800"),  # after the 1h snapshot
    ]
    ask, bid, age = snapshot_quote(candles, ts(CLOSE - timedelta(hours=1)))
    assert (ask, bid) == (92, 90)
    assert round(age) == 270  # 4.5h of staleness, reported rather than hidden


def test_snapshot_skips_candles_missing_a_side():
    candles = [
        candle(CLOSE - timedelta(hours=3), "0.9100", "0.8900"),
        candle(CLOSE - timedelta(hours=2), None, "0.9000"),
    ]
    ask, bid, _ = snapshot_quote(candles, ts(CLOSE - timedelta(hours=1)))
    assert (ask, bid) == (91, 89)


def test_snapshot_none_when_nothing_before_it():
    candles = [candle(CLOSE - timedelta(minutes=10), "0.9900", "0.9800")]
    assert snapshot_quote(candles, ts(CLOSE - timedelta(hours=1))) is None
    assert snapshot_quote([], ts(CLOSE)) is None


def test_volume_before_window_is_half_open():
    snap = CLOSE - timedelta(hours=1)
    candles = [
        candle(snap - timedelta(minutes=60), "0.9", "0.9", volume="100"),  # on the lower edge: excluded
        candle(snap - timedelta(minutes=30), "0.9", "0.9", volume="5"),
        candle(snap, "0.9", "0.9", volume="2"),  # on the upper edge: included
        candle(snap + timedelta(minutes=1), "0.9", "0.9", volume="50"),
    ]
    assert volume_before(candles, ts(snap)) == 7


# --- build_rows_for_market ---------------------------------------------------


def test_rows_one_per_lag_with_both_sides_and_outcome():
    candles = [candle(CLOSE - timedelta(hours=7), "0.9400", "0.9200")]
    rows = build_rows_for_market(market(result="yes"), CFG, candles)
    assert [r["Lag_Hours"] for r in rows] == [1.0, 6.0]
    first = rows[0]
    assert (first["Yes_Ask_Cents"], first["Yes_Bid_Cents"]) == (94, 92)
    assert first["Yes_Won"] == 1 and first["Result"] == "yes"
    assert set(first) == set(FIELDNAMES)


def test_rows_skip_lags_before_market_opened():
    opened = (CLOSE - timedelta(hours=3)).isoformat().replace("+00:00", "Z")
    candles = [candle(CLOSE - timedelta(hours=2, minutes=30), "0.9400", "0.9200")]
    rows = build_rows_for_market(market(open_time=opened), CFG, candles)
    assert [r["Lag_Hours"] for r in rows] == [1.0]  # the 6h snapshot predates open


def test_rows_skip_unresolved_or_scalar_results():
    candles = [candle(CLOSE - timedelta(hours=7), "0.9400", "0.9200")]
    assert build_rows_for_market(market(result=""), CFG, candles) == []
    assert build_rows_for_market(market(result="scalar"), CFG, candles) == []


def test_rows_accept_historical_candle_format():
    candles = [candle(CLOSE - timedelta(hours=7), "0.9400", "0.9200", live=False)]
    rows = build_rows_for_market(market(), CFG, candles)
    assert rows and rows[0]["Yes_Ask_Cents"] == 94


# --- select_events -----------------------------------------------------------


def _events(n, per_event=3):
    out = []
    for i in range(n):
        close = (CLOSE + timedelta(hours=i)).isoformat()
        for j in range(per_event):
            out.append({"ticker": f"E{i}-M{j}", "event_ticker": f"E{i}", "close_time": close})
    return out


def test_select_events_stride_keeps_whole_events():
    kept = select_events(_events(10), stride=4)
    assert {m["event_ticker"] for m in kept} == {"E0", "E4", "E8"}
    assert len(kept) == 9  # every market of a kept event, none of the others


def test_select_events_stride_one_is_identity():
    ms = _events(5)
    assert select_events(ms, 1) == ms


# --- CSV round trip ----------------------------------------------------------


def test_append_rows_header_once_and_resume_keys(tmp_path):
    path = str(tmp_path / "out.csv")
    candles = [candle(CLOSE - timedelta(hours=7), "0.9400", "0.9200")]
    append_rows(path, build_rows_for_market(market(), CFG, candles))
    append_rows(path, build_rows_for_market(market(ticker="KXTEST-26OCT02-T82"), CFG, candles))
    with open(path, newline="") as f:
        assert len(list(csv.DictReader(f))) == 4
    assert load_done_markets(path) == {"KXTEST-26OCT02-T81", "KXTEST-26OCT02-T82"}
    assert load_done_markets(str(tmp_path / "missing.csv")) == set()


# --- failure handling: a failed fetch must never look like "no data" -----------

import argparse

import pytest
import requests

import build_nonsports_research_dataset as bnr
from build_nonsports_research_dataset import FetchError


class FakeResponse:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


class FakeSession:
    """Plays back scripted responses; an Exception instance in the script is raised."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        item = self.script.pop(0) if self.script else self.script_last
        self.script_last = item
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(bnr.time, "sleep", lambda s: None)


def use_session(monkeypatch, script):
    sess = FakeSession(script)
    monkeypatch.setattr(bnr, "get_session", lambda: sess)
    return sess


def test_get_json_returns_payload_on_200(monkeypatch, no_sleep):
    use_session(monkeypatch, [FakeResponse(200, {"ok": 1})])
    assert bnr.get_json("u") == {"ok": 1}


def test_get_json_404_is_none_not_an_error(monkeypatch, no_sleep):
    use_session(monkeypatch, [FakeResponse(404)])
    assert bnr.get_json("u") is None


def test_get_json_retries_through_a_blip(monkeypatch, no_sleep):
    sess = use_session(monkeypatch, [requests.ConnectionError("reset"), FakeResponse(503), FakeResponse(200, {"ok": 2})])
    assert bnr.get_json("u") == {"ok": 2}
    assert sess.calls == 3


def test_get_json_raises_when_retries_exhausted(monkeypatch, no_sleep):
    sess = use_session(monkeypatch, [requests.ConnectionError("down")])
    with pytest.raises(FetchError):
        bnr.get_json("u")
    assert sess.calls == bnr.MAX_RETRIES


def test_get_json_raises_immediately_on_client_error(monkeypatch, no_sleep):
    sess = use_session(monkeypatch, [FakeResponse(400)])
    with pytest.raises(FetchError):
        bnr.get_json("u")
    assert sess.calls == 1


def test_resilient_waits_for_the_api_then_retries(monkeypatch, no_sleep):
    sess = use_session(monkeypatch, [FakeResponse(400), FakeResponse(200, {"ok": 3})])
    monkeypatch.setattr(bnr, "wait_for_api", lambda *a, **k: True)
    assert bnr.get_json_resilient("u") == {"ok": 3}
    assert sess.calls == 2


def test_resilient_raises_if_the_api_never_returns(monkeypatch, no_sleep):
    use_session(monkeypatch, [FakeResponse(400)])
    monkeypatch.setattr(bnr, "wait_for_api", lambda *a, **k: False)
    with pytest.raises(FetchError):
        bnr.get_json_resilient("u")


def test_wait_for_api_returns_once_a_probe_succeeds(monkeypatch, no_sleep):
    probes = iter([False, False, True])
    monkeypatch.setattr(bnr, "api_reachable", lambda: next(probes))
    assert bnr.wait_for_api(max_wait_seconds=3600) is True


def test_wait_for_api_gives_up_after_the_deadline(monkeypatch, no_sleep):
    monkeypatch.setattr(bnr, "api_reachable", lambda: False)
    assert bnr.wait_for_api(max_wait_seconds=0) is False


def test_failed_listing_raises_instead_of_returning_an_empty_list(monkeypatch, no_sleep):
    use_session(monkeypatch, [requests.ConnectionError("down")])
    monkeypatch.setattr(bnr, "wait_for_api", lambda *a, **k: False)
    with pytest.raises(FetchError):
        bnr.list_series_markets("KXTEST", None)


def test_genuine_404_listing_is_an_empty_series(monkeypatch, no_sleep):
    use_session(monkeypatch, [FakeResponse(404)])
    assert bnr.list_series_markets("KXTEST", None) == []


def test_fetch_candles_none_on_failure_but_empty_list_on_no_trading(monkeypatch, no_sleep):
    mkt = {"ticker": "KXTEST-1", "_source": "live"}
    use_session(monkeypatch, [FakeResponse(200, {"candlesticks": []})])
    assert bnr.fetch_candles(mkt, "KXTEST", 0, 1) == []
    use_session(monkeypatch, [requests.ConnectionError("down")])
    monkeypatch.setattr(bnr, "wait_for_api", lambda *a, **k: False)
    assert bnr.fetch_candles(mkt, "KXTEST", 0, 1) is None


def test_run_series_listing_failure_prints_no_done_line(monkeypatch, capsys):
    def boom(*a, **k):
        raise FetchError("down")

    monkeypatch.setattr(bnr, "list_series_markets", boom)
    args = argparse.Namespace(since=None, limit_markets=0, workers=1, out="unused.csv")
    assert bnr.run_series(SeriesConfig("KXTEST", "weather"), args, set()) is False
    out = capsys.readouterr().out
    assert "FAILED to list markets" in out and "done." not in out
