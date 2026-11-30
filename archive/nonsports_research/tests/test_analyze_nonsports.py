"""Tests for analyze_nonsports.

The statistics are the part that can silently manufacture an edge, so these
pin down: the fee formula, favorite-side/PnL derivation, that the bootstrap
resamples events (not rows), Benjamini-Hochberg, and the train/holdout split.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from analyze_nonsports import (
    add_favorite,
    apply_filters,
    assign_split,
    benjamini_hochberg,
    cluster_bootstrap_mean,
    fee_cents,
    one_sided_p,
)


def frame(rows):
    base = {
        "Family": "weather", "Series_Ticker": "KXT", "Event_Ticker": "E1", "Lag_Hours": 1.0,
        "Quote_Age_Min": 1.0, "Close_UTC": pd.Timestamp("2026-01-01", tz="UTC"),
    }
    return pd.DataFrame([{**base, **r} for r in rows])


# --- fee ---------------------------------------------------------------------


def test_fee_matches_quadratic_formula():
    assert fee_cents(90) == pytest.approx(0.63)
    assert fee_cents(50) == pytest.approx(1.75)  # peak of P*(1-P)
    assert fee_cents(99) == pytest.approx(0.0693)
    assert fee_cents(90, multiplier=0.5) == pytest.approx(0.315)


# --- favorite side and PnL -----------------------------------------------------


def test_yes_favorite_wins_and_loses():
    df = add_favorite(frame([
        {"Yes_Ask_Cents": 92, "Yes_Bid_Cents": 90, "Yes_Won": 1},
        {"Yes_Ask_Cents": 92, "Yes_Bid_Cents": 90, "Yes_Won": 0},
    ]))
    assert list(df["Fav_Side"]) == ["yes", "yes"]
    assert list(df["Fav_Ask"]) == [92, 92]
    assert list(df["Gross_PnL"]) == [8, -92]
    assert df["Net_PnL"].iloc[0] == pytest.approx(8 - fee_cents(92))


def test_no_favorite_uses_complement_of_yes_bid():
    # yes bid 4 -> NO ask = 96. NO wins when Yes_Won == 0.
    df = add_favorite(frame([
        {"Yes_Ask_Cents": 6, "Yes_Bid_Cents": 4, "Yes_Won": 0},
        {"Yes_Ask_Cents": 6, "Yes_Bid_Cents": 4, "Yes_Won": 1},
    ]))
    assert list(df["Fav_Side"]) == ["no", "no"]
    assert list(df["Fav_Ask"]) == [96, 96]
    assert list(df["Fav_Won"]) == [1, 0]
    assert list(df["Gross_PnL"]) == [4, -96]


def test_filters_drop_stale_wide_crossed_and_out_of_range():
    df = add_favorite(frame([
        {"Yes_Ask_Cents": 92, "Yes_Bid_Cents": 90, "Yes_Won": 1},                       # keep
        {"Yes_Ask_Cents": 92, "Yes_Bid_Cents": 90, "Yes_Won": 1, "Quote_Age_Min": 31},  # stale
        {"Yes_Ask_Cents": 95, "Yes_Bid_Cents": 88, "Yes_Won": 1},                       # spread 7
        {"Yes_Ask_Cents": 90, "Yes_Bid_Cents": 92, "Yes_Won": 1},                       # crossed
        {"Yes_Ask_Cents": 70, "Yes_Bid_Cents": 68, "Yes_Won": 1},                       # not a 85c+ favorite
        {"Yes_Ask_Cents": 100, "Yes_Bid_Cents": 99, "Yes_Won": 1},                      # 100c: no upside
    ]))
    assert len(apply_filters(df)) == 1


# --- bootstrap ---------------------------------------------------------------


def test_cluster_bootstrap_point_estimate_is_row_mean():
    vals = [1.0, 2.0, 3.0, 10.0]
    point, boots = cluster_bootstrap_mean(vals, ["a", "a", "b", "c"], 200, np.random.default_rng(0))
    assert point == pytest.approx(4.0)
    assert boots.shape == (200,)


def test_cluster_bootstrap_is_wider_than_row_bootstrap_for_correlated_rows():
    # 40 events, each 25 identical rows: rows are perfectly correlated within an event.
    rng = np.random.default_rng(1)
    event_means = rng.normal(0, 5, size=40)
    vals = np.repeat(event_means, 25)
    events = np.repeat(np.arange(40), 25)
    _, clustered = cluster_bootstrap_mean(vals, events, 2000, np.random.default_rng(2))
    _, naive = cluster_bootstrap_mean(vals, np.arange(len(vals)), 2000, np.random.default_rng(2))
    assert clustered.std() > 3 * naive.std()


def test_one_sided_p_is_never_zero_and_tracks_sign():
    assert one_sided_p(np.full(1000, 5.0)) > 0
    assert one_sided_p(np.full(1000, 5.0)) < 0.01
    assert one_sided_p(np.full(1000, -5.0)) > 0.99


# --- Benjamini-Hochberg ------------------------------------------------------


def test_bh_known_example():
    p = [0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, 0.212, 0.216]
    keep = benjamini_hochberg(p, q=0.05)
    # thresholds q*i/10: 0.005, 0.01, 0.015, ... -> only the first two pass
    assert list(keep) == [True, True] + [False] * 8


def test_bh_keeps_everything_below_the_largest_passing_rank():
    # rank 3 (0.03) passes its threshold 0.06*3/4 = 0.045 even though rank 2 (0.04) would not
    keep = benjamini_hochberg([0.01, 0.04, 0.03, 0.9], q=0.06)
    assert list(keep) == [True, True, True, False]


def test_bh_empty_and_none_pass():
    assert benjamini_hochberg([], 0.1).size == 0
    assert not benjamini_hochberg([0.5, 0.9], 0.1).any()


# --- split -------------------------------------------------------------------


def test_split_holds_out_most_recent_days_per_series():
    days = pd.date_range("2026-01-01", periods=10, tz="UTC")
    df = pd.DataFrame({"Series_Ticker": "KXT", "Close_UTC": days})
    out = assign_split(df, holdout_fraction=0.3)
    assert list(out["Split"]) == ["train"] * 7 + ["holdout"] * 3


def test_split_is_independent_per_series():
    a = pd.DataFrame({"Series_Ticker": "A", "Close_UTC": pd.date_range("2025-01-01", periods=10, tz="UTC")})
    b = pd.DataFrame({"Series_Ticker": "B", "Close_UTC": pd.date_range("2026-06-01", periods=10, tz="UTC")})
    out = assign_split(pd.concat([a, b], ignore_index=True), holdout_fraction=0.3)
    assert (out[out["Series_Ticker"] == "A"]["Split"] == "holdout").sum() == 3
    assert (out[out["Series_Ticker"] == "B"]["Split"] == "holdout").sum() == 3


# --- information thresholds, power, and end-to-end controls ---------------------

import analyze_nonsports as an


def synth(n_events=1500, rows_per_event=3, ask=94, edge_cents=0.0, seed=7, win_prob=None):
    """Raw-like frame: one family/lag, every row a 94c favorite, outcomes drawn at break-even + edge."""
    rng = np.random.default_rng(seed)
    p = win_prob if win_prob is not None else (ask + fee_cents(ask) + edge_cents) / 100.0
    rows = []
    for d in range(n_events):
        close = pd.Timestamp("2020-01-01", tz="UTC") + pd.Timedelta(days=d)
        for r in range(rows_per_event):
            rows.append({"Family": "weather", "Series_Ticker": "KXT", "Event_Ticker": f"E{d}",
                         "Lag_Hours": 1.0, "Yes_Ask_Cents": ask, "Yes_Bid_Cents": ask - 1,
                         "Yes_Won": int(rng.random() < p), "Quote_Age_Min": 1.0, "Close_UTC": close})
    return pd.DataFrame(rows)


def test_add_blocks_groups_consecutive_days():
    days = pd.to_datetime(["1970-01-08", "1970-01-14", "1970-01-15"], utc=True)  # epoch days 7, 13, 14
    out = an.add_blocks(pd.DataFrame({"Close_UTC": days}), block_days=7)
    assert list(out["Block"]) == [1, 1, 2]


@pytest.mark.parametrize("n_events,loss_events,net,p,expected", [
    (0, 0, 1.0, 0.01, "NO_HOLDOUT_DATA"),
    (200, 9, 1.0, 0.01, "INCONCLUSIVE"),
    (200, 10, 1.0, 0.01, "PASS"),
    (200, 30, 1.0, 0.20, "FAIL"),
    (200, 30, -0.5, 0.01, "FAIL"),
])
def test_holdout_status_rules(n_events, loss_events, net, p, expected):
    assert an.holdout_status(n_events, loss_events, net, p) == expected


def test_holdout_status_missing_cell_is_no_data():
    assert an.holdout_status(float("nan"), 0, 0.0, 1.0) == "NO_HOLDOUT_DATA"


def test_untested_reason_priority():
    c = {"n_events": 500, "n_blocks": 100, "loss_events": 50}
    assert an.untested_reason(c, 100, 30, 20) is None
    assert an.untested_reason({**c, "n_events": 99}, 100, 30, 20) == "few_events"
    assert an.untested_reason({**c, "n_blocks": 29}, 100, 30, 20) == "few_blocks"
    assert an.untested_reason({**c, "loss_events": 19}, 100, 30, 20) == "few_losses"


def test_cell_that_never_lost_is_untestable_not_certain():
    """The trap: zero losses collapses the bootstrap to one point; it must not look significant."""
    df = an.prepare(synth(win_prob=1.0))
    tested, untested = an.run_grid(df, "train", 200, np.random.default_rng(0))
    assert tested.empty
    assert list(untested["reason"]) == ["few_losses"]
    row = untested.iloc[0]
    assert row["n_losses"] == 0
    assert row["loss_rate"] == 0.0
    assert 2.5 / row["n_events"] < row["loss_rate_upper95"] < 3.2 / row["n_events"]  # close to the rule of three
    assert row["loss_rate_upper95"] > 0  # an honest bound, not "zero"


def test_evaluate_cell_reports_mde_from_the_bootstrap_se():
    df = an.prepare(synth(edge_cents=0.0))
    cell = df[df["Split"] == "train"]
    out = an.evaluate_cell(cell, 300, np.random.default_rng(1))
    assert out["mde_cents"] == pytest.approx(an.MDE_Z * out["se"])
    assert out["se"] > 0 and out["n_blocks"] > 100


def test_simulate_break_even_has_zero_expected_net_pnl():
    df = an.prepare(synth(n_events=3000))
    sim = an.simulate_break_even(df, np.random.default_rng(3))
    assert abs(sim["Net_PnL"].mean()) < 1.0  # sd ~ 24c / sqrt(9000) ~ 0.25c


def test_pipeline_finds_a_planted_edge():
    df = an.prepare(synth(edge_cents=4.0))
    res = an.analyze_frame(df, 400, np.random.default_rng(5))
    assert len(res["nominated"]) == 1
    assert list(res["verdict"]["holdout_status"]) == ["PASS"]


def test_pipeline_finds_nothing_when_there_is_no_edge():
    df = an.prepare(synth(edge_cents=0.0))
    res = an.analyze_frame(df, 400, np.random.default_rng(5))
    assert res["nominated"].empty


def test_pipeline_does_not_nominate_a_negative_edge():
    df = an.prepare(synth(edge_cents=-3.0))
    res = an.analyze_frame(df, 400, np.random.default_rng(5))
    assert res["nominated"].empty


def test_null_check_rarely_invents_an_edge():
    df = an.prepare(synth(n_events=900))
    out = an.null_check(df, n_sims=12, n_boot=200, rng=np.random.default_rng(11))
    assert len(out) == 12
    assert out["holdout_pass"].sum() == 0  # needs a train nomination AND a holdout pass
    assert (out["nominated"] > 0).mean() <= 0.35  # BH level is 10%; loose bound for 12 sims


def test_loss_rate_upper_bound_matches_rule_of_three_with_no_losses():
    assert an.loss_rate_upper_bound(0.0, 100) == pytest.approx(0.0263, abs=0.001)


def test_loss_rate_upper_bound_is_above_the_observed_rate_when_losses_exist():
    # the old rule-of-three shortcut would have said 3/300 = 1% here: wrong with 19 losses seen
    assert an.loss_rate_upper_bound(19 / 307, 307) > 19 / 307
    assert an.loss_rate_upper_bound(19 / 307, 307) > 0.08


def test_loss_rate_upper_bound_shrinks_with_more_events_and_stays_in_range():
    assert an.loss_rate_upper_bound(0.02, 1000) < an.loss_rate_upper_bound(0.02, 100)
    assert 0.0 <= an.loss_rate_upper_bound(1.0, 5) <= 1.0
    assert an.loss_rate_upper_bound(0.0, 0) <= 1.0  # degenerate input does not blow up


def test_load_dataset_keeps_rows_with_fractional_second_close_times(tmp_path):
    """Some gas markets close at e.g. 13:51:29.310828Z; a single inferred format used to drop them silently."""
    rows = [{"Series_Ticker": "KXT", "Yes_Ask_Cents": 50, "Yes_Bid_Cents": 49, "Yes_Won": 1, "Lag_Hours": 1.0,
             "Quote_Age_Min": 1.0, "Vol_Prior_60m": 0.0, "Close_UTC": c}
            for c in ["2023-10-03T05:00:00Z", "2023-10-04T13:51:29.310828Z", "2023-10-05T05:00:00Z"]]
    path = tmp_path / "d.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    assert len(an.load_dataset(str(path))) == 3
