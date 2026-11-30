"""Tests for the autoresearch harness: the rules that keep the loop honest."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

import harness as h


def make_raw(n_days=1400, p_fav=0.8112, ask=80, seed=3, series="KXT", lag=1.0):
    """Synthetic dataset: each day one event of 3 contracts (favorite YES + two others), exactly one YES."""
    rng = np.random.default_rng(seed)
    rows = []
    for d in range(n_days):
        close = pd.Timestamp("2022-01-01", tz="UTC") + pd.Timedelta(days=d)
        fav_wins = rng.random() < p_fav
        winner = 0 if fav_wins else int(rng.integers(1, 3))
        for i, (a, b, st, fl, cp) in enumerate([(ask, ask - 1, "between", 70, 71),
                                                (12, 11, "between", 72, 73),
                                                (10, 9, "greater", 73, np.nan)]):
            rows.append({"Family": "weather", "Series_Ticker": series, "Event_Ticker": f"{series}-E{d}",
                         "Market_Ticker": f"{series}-E{d}-M{i}", "Strike_Type": st, "Floor_Strike": fl,
                         "Cap_Strike": cp, "Close_UTC": close.isoformat(), "Lag_Hours": lag,
                         "Snapshot_UTC": (close - pd.Timedelta(hours=lag)).isoformat(),
                         "Yes_Ask_Cents": a, "Yes_Bid_Cents": b, "Quote_Age_Min": 1.0, "Vol_Prior_60m": 5.0,
                         "Market_Total_Volume": 100.0, "Result": "yes" if i == winner else "no",
                         "Yes_Won": int(i == winner)})
    return pd.DataFrame(rows)


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(h, "STATE_DIR", str(tmp_path / "state"))
    return tmp_path


def build(state, **kw):
    csv = state / "raw.csv"
    make_raw(**kw).to_csv(csv, index=False)
    return h.build_views(str(csv), ["KXT"])


FAV = {"name": "fav 78-82", "rationale": "x", "mode": "single", "side": "favorite", "ask_min": 78, "ask_max": 82,
       "filters": []}


# --- splits ------------------------------------------------------------------------


def test_three_way_split_is_chronological_and_disjoint(state):
    meta = build(state)
    tr, va, vt = (h.load_split(s) for s in ("train", "validation", "vault"))
    assert tr["Close_UTC"].max() < va["Close_UTC"].min() <= va["Close_UTC"].max() < vt["Close_UTC"].min()
    assert set(tr["Event_Ticker"]).isdisjoint(va["Event_Ticker"]) and set(va["Event_Ticker"]).isdisjoint(vt["Event_Ticker"])
    total = sum(m["events"] for m in meta["splits"].values())
    assert total == 1400
    assert meta["splits"]["train"]["events"] == 700 and meta["splits"]["vault"]["events"] == 420


def test_split_cutoffs_are_global_across_series():
    """A date must have ONE label for every series (cities share weather regimes)."""
    a = make_raw(n_days=300, series="KXA")
    b = make_raw(n_days=200, series="KXB", seed=9)
    a["Close_UTC"] = pd.to_datetime(a["Close_UTC"], utc=True)
    b["Close_UTC"] = pd.to_datetime(b["Close_UTC"], utc=True) + pd.Timedelta(days=100)  # starts later
    raw = pd.concat([a, b]).reset_index(drop=True)
    lab = h.assign_three_way(raw)
    by_day = pd.DataFrame({"day": raw["Close_UTC"].dt.normalize(), "lab": lab}).groupby("day")["lab"].nunique()
    assert by_day.max() == 1
    assert (lab == "train").any() and (lab == "validation").any() and (lab == "vault").any()


# --- specs ----------------------------------------------------------------------------


def test_spec_hash_ignores_name_rationale_and_filter_order():
    f1 = {"feature": "lag_hours", "op": ">=", "value": 1}
    f2 = {"feature": "month", "op": "in", "value": [1, 2]}
    a = {**FAV, "name": "a", "rationale": "r1", "filters": [f1, f2]}
    b = {**FAV, "name": "b", "rationale": "r2", "filters": [f2, f1]}
    assert h.spec_hash(a) == h.spec_hash(b)
    assert h.spec_hash({**a, "ask_max": 83}) != h.spec_hash(a)


@pytest.mark.parametrize("bad,msg", [
    ({**FAV, "mode": "other"}, "mode"),
    ({**FAV, "side": "maybe"}, "side"),
    ({**FAV, "ask_min": 90, "ask_max": 80}, "ask_min"),
    ({**FAV, "filters": [{"feature": "Yes_Won", "op": ">=", "value": 1}]}, "not allowed"),
    ({**FAV, "filters": [{"feature": "month", "op": "~", "value": 1}]}, "op"),
    ({**FAV, "filters": [{"feature": "month", "op": "between", "value": 3}]}, "between"),
    ({**FAV, "filters": [{"feature": "month", "op": ">=", "value": 1}] * 7}, "at most"),
    ({"mode": "basket", "basket": "both", "filters": []}, "basket"),
    ({"mode": "basket", "basket": "yes_all", "filters": [{"feature": "spread", "op": ">=", "value": 1}]}, "not allowed"),
])
def test_validate_spec_rejects_bad_specs(bad, msg):
    with pytest.raises(h.HarnessError, match=msg):
        h.validate_spec(bad)


def test_outcome_columns_are_not_filterable():
    for banned in ("Yes_Won", "Result", "won", "net_pnl"):
        with pytest.raises(h.HarnessError):
            h.validate_spec({**FAV, "filters": [{"feature": banned, "op": ">=", "value": 0}]})


# --- evaluation and the planted-edge / null controls -----------------------------------


def test_eval_train_is_deterministic_and_logged(state):
    build(state)
    r1, r2 = h.eval_train(FAV), h.eval_train(FAV)
    assert r1["net_pnl"] == r2["net_pnl"] and r1["hash"] == r2["hash"]
    assert [x["kind"] for x in h.ledger_read()] == ["train", "train"]
    assert h.status()["train_evals"] == 2 and h.status()["distinct_specs_explored"] == 1


def test_no_edge_fails_validation_and_planted_edge_succeeds(state):
    build(state, p_fav=0.8112)
    assert h.confirm_validation(FAV)["passed"] is False
    with pytest.raises(h.HarnessError, match="not passed validation"):
        h.vault_test(FAV)

    build(state, p_fav=0.88, seed=4)  # new views; fresh ledger below
    (state / "state" / "ledger.jsonl").unlink()
    v = h.confirm_validation(FAV)
    assert v["passed"] is True and v["gate_ok"] is True
    out = h.vault_test(FAV)
    assert out["success"] is True and out["net_pnl"] > h.MIN_NET_CENTS
    assert h.status()["success"] is True and h.status()["success_spec"] == out["hash"]


# --- one-look rules and the budget --------------------------------------------------------


def test_validation_is_a_single_look_per_spec(state):
    build(state)
    h.confirm_validation(FAV)
    with pytest.raises(h.HarnessError, match="single validation look"):
        h.confirm_validation({**FAV, "name": "renamed only"})
    h.confirm_validation({**FAV, "ask_max": 83})  # a changed spec is a NEW hypothesis


def test_vault_is_a_single_look_and_closes_after_success(state):
    build(state, p_fav=0.88, seed=4)
    h.confirm_validation(FAV)
    h.vault_test(FAV)
    with pytest.raises(h.HarnessError):
        h.vault_test(FAV)
    other = {**FAV, "ask_max": 83}
    h.confirm_validation(other)
    with pytest.raises(h.HarnessError, match="already has a successful spec"):
        h.vault_test(other)


def test_vault_budget_is_enforced(state):
    build(state, p_fav=0.88, seed=4)
    for i in range(h.N_VAULT_MAX):
        h.ledger_append({"kind": "vault", "hash": f"fake{i}", "success": False})
    h.confirm_validation(FAV)
    with pytest.raises(h.HarnessError, match="budget"):
        h.vault_test(FAV)


def test_vault_alpha_is_bonferroni_over_the_budget():
    assert h.alpha_vault() == pytest.approx(h.ALPHA_TOTAL / h.N_VAULT_MAX)


# --- gates ---------------------------------------------------------------------------------


def test_thin_samples_fail_the_gates(state):
    build(state)
    tiny = {**FAV, "filters": [{"feature": "month", "op": "==", "value": 1}, {"feature": "dow", "op": "==", "value": 0}]}
    r = h.eval_train(tiny)
    assert r["gate_ok"] is False and r["gate_reasons"]


def test_quality_rules_cannot_be_overridden(state):
    csv = state / "raw.csv"
    raw = make_raw(n_days=400)
    raw["Quote_Age_Min"] = 99.0  # every quote stale
    raw.to_csv(csv, index=False)
    h.build_views(str(csv), ["KXT"])
    assert h.eval_train(FAV)["n_units"] == 0


# --- baskets ----------------------------------------------------------------------------------


def test_basket_arithmetic_and_completeness(state):
    build(state, n_days=400)
    train = h.load_split("train")
    yes_all = h.evaluate(train, {"mode": "basket", "basket": "yes_all", "filters": []})
    assert yes_all["mean_cost"] == pytest.approx(102.0)           # 80 + 12 + 10
    units, incomplete, non_part = h.basket_units(train, "yes_all")
    assert incomplete == 0 and non_part == 0
    fee = float(h.fee_cents(np.array([80, 12, 10])).sum())
    assert units["net_pnl"].iloc[0] == pytest.approx(100 - 102 - fee)
    no_all, _, _ = h.basket_units(train, "no_all")
    no_cost = (100 - 79) + (100 - 11) + (100 - 9)                  # 21 + 89 + 91 = 201
    fee_no = float(h.fee_cents(np.array([21, 89, 91])).sum())
    assert no_all["net_pnl"].iloc[0] == pytest.approx(100 * 2 - no_cost - fee_no)


def test_basket_skips_events_with_a_missing_leg(state):
    csv = state / "raw.csv"
    raw = make_raw(n_days=400)
    # drop one leg at this lag for the first 50 events, but keep it in the dataset at another lag so the event is known to have 3 legs
    extra = raw[raw["Market_Ticker"].str.endswith("M2")].head(50).copy().assign(Lag_Hours=6.0)
    raw = raw[~(raw["Market_Ticker"].str.endswith("M2") & raw["Event_Ticker"].isin(extra["Event_Ticker"]))]
    pd.concat([raw, extra]).to_csv(csv, index=False)
    h.build_views(str(csv), ["KXT"])
    whole = pd.concat([h.load_split(s) for s in ("train", "validation", "vault")])
    _, incomplete, _ = h.basket_units(whole[whole["Lag_Hours"] == 1.0], "yes_all")
    assert incomplete == 50


# --- history ---------------------------------------------------------------------------------------


def test_history_tracks_stage_and_notes(state):
    build(state)
    h.eval_train(FAV)
    h.confirm_validation(FAV)
    h.add_note(FAV, "no edge: win rate equals break-even")
    (row,) = h.history()
    assert row["stage"] == "validation" and row["train_evals"] == 1 and "break-even" in row["note"]
    assert row["validation_passed"] is False
