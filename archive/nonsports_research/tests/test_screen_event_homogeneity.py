"""Tests for the event-homogeneity screen: it must pass NBA-like series and reject one-off-driven ones."""

from __future__ import annotations

import pandas as pd

import screen_event_homogeneity as sh


def series_frame(n_events=300, mkts=6, vol=100.0, gap_days=1, whale=None, start="2023-01-01", tag="a"):
    rows = []
    for i in range(n_events):
        close = pd.Timestamp(start, tz="UTC") + pd.Timedelta(days=i * gap_days)
        v = whale if (whale and i == 10) else vol
        for j in range(mkts):
            rows.append({"event": f"{tag}{i}", "close": close.isoformat(), "volume": v / mkts})
    return pd.DataFrame(rows)


def test_regular_series_passes_every_criterion():
    s = sh.summarize(series_frame())
    assert s["events"] == 300 and s["mkts_per_event"] == 6.0 and s["mkts_cv"] == 0.0
    assert all(sh.flags(s).values())


def test_one_whale_event_is_flagged():
    s = sh.summarize(series_frame(whale=100_000.0))
    f = sh.flags(s)
    assert f["no_whale_events"] is False and f["enough_events"] is True


def test_too_few_events_and_long_gaps_are_flagged():
    assert sh.flags(sh.summarize(series_frame(n_events=40)))["enough_events"] is False
    gappy = pd.concat([series_frame(n_events=150), series_frame(n_events=150, start="2024-06-01", tag="b")])
    assert sh.flags(sh.summarize(gappy))["steady_cadence"] is False


def test_varying_market_counts_are_flagged_as_different_shapes():
    mixed = pd.concat([series_frame(n_events=150, mkts=2), series_frame(n_events=150, mkts=30, start="2024-01-01", tag="b")])
    assert sh.flags(sh.summarize(mixed))["same_shape"] is False


def test_empty_series_has_no_flags():
    assert sh.summarize(pd.DataFrame()) == {"events": 0} and sh.flags({"events": 0}) == {}


def test_fractional_second_close_times_parse():
    m = series_frame(n_events=3)
    m.loc[0, "close"] = "2023-01-01T13:51:29.310828Z"
    assert sh.summarize(m)["events"] == 3
