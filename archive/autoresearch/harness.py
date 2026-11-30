"""Autoresearch harness: the rules of the game, enforced in code.

Three agents (hypothesis, research, governance) never touch the statistics
directly. They call this harness, which guarantees:

  * THREE SPLITS by time, global cutoffs: train (first 50% of close dates),
    validation (next 20%), vault (last 30%). Agents read only the train view.
  * A hypothesis is a declarative JSON spec, evaluated identically every time.
  * Train evaluations are unlimited but every one is LOGGED (the ledger is
    append-only). A high count is a dredging signal governance can act on.
  * Validation gives each spec ONE look. Vault gives each spec ONE look and only
    if validation passed, and the whole project has a fixed vault budget.
  * The vault threshold is ALPHA_TOTAL / N_VAULT_MAX (Bonferroni over the
    budgeted looks), so "significant" still means something after many tries.
  * Success (the stop condition) = a spec passes the vault threshold, with a
    positive net PnL of at least MIN_NET_CENTS and enough independent units.

Hypothesis spec (JSON):
  {"name": str, "rationale": str,
   "mode": "single" | "basket",
   "side": "yes"|"no"|"favorite"|"longshot",          # single only
   "ask_min": 1..99, "ask_max": 1..99,                 # single only: ask of the side bought
   "basket": "yes_all"|"no_all",                       # basket only: one leg per contract in an event
   "filters": [{"feature": F, "op": ">="|"<="|"=="|"between"|"in", "value": v}, ...]}

Single mode buys one contract per snapshot row and holds to settlement. Basket
mode buys the same side of EVERY contract in an event at once (the contracts of
an event are mutually exclusive and exhaustive, so the payoff is known).

CLI:  python autoresearch/harness.py build-views | describe | eval-train SPEC
      | confirm SPEC | vault SPEC | note SPEC --text T | history | status
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, "misprice_discovery"))

from analyze_nonsports import (  # noqa: E402
    BLOCK_DAYS,
    MAX_QUOTE_AGE_MIN,
    MAX_SPREAD_CENTS,
    MDE_Z,
    add_blocks,
    cluster_bootstrap_mean,
    fee_cents,
    load_dataset,
    one_sided_p,
)

STATE_DIR = os.environ.get("AUTORESEARCH_STATE", os.path.join(HERE, "state"))
DATASET = os.path.join(HERE, os.pardir, "kalshi_nonsports_research_dataset.csv")
DEFAULT_SERIES = ["KXHIGHNY", "KXHIGHCHI", "KXHIGHMIA"]  # complete series only

SPLIT_FRACTIONS = {"train": 0.5, "validation": 0.2, "vault": 0.3}
ALPHA_VALIDATION = 0.05   # one-sided gate to earn a vault look
ALPHA_TOTAL = 0.05        # family-wise error budget for the whole project
N_VAULT_MAX = 6           # total vault looks allowed, ever
MIN_NET_CENTS = 0.5       # economic floor for success
MIN_EVENTS, MIN_BLOCKS, MIN_RARE_EVENTS = 100, 30, 20
N_BOOTSTRAP = 3000
SEED = 20261106
MAX_FILTERS = 6

FEATURES = {
    # row features
    "series": "cat", "lag_hours": "num", "strike_type": "cat", "strike_group": "cat", "month": "num", "dow": "num",
    "spread": "num", "quote_age_min": "num", "vol_prior_60m": "num", "market_total_volume": "num",
    "yes_ask": "num", "yes_bid": "num", "yes_mid": "num", "strike_center": "num",
    # event-level features (computed per event and lag across all contracts)
    "evt_n": "num", "evt_sum_yes_ask": "num", "evt_sum_yes_bid": "num", "evt_overround": "num",
    "evt_yes_mid_rank": "num",
}
BASKET_FEATURES = {"series", "lag_hours", "month", "dow", "evt_n", "evt_sum_yes_ask", "evt_sum_yes_bid",
                   "evt_overround"}
OPS = {">=", "<=", "==", "between", "in"}
SIDES = {"yes", "no", "favorite", "longshot"}
BASKETS = {"yes_all", "no_all"}


class HarnessError(Exception):
    """A rule of the game was broken (bad spec, repeated look, split access...)."""


def path(name: str) -> str:
    return os.path.join(STATE_DIR, name)


# ----------------------------------------------------------------------------
# Data views
# ----------------------------------------------------------------------------


def assign_three_way(df: pd.DataFrame, fractions=SPLIT_FRACTIONS) -> pd.Series:
    """Chronological split by distinct close date, with GLOBAL cutoffs shared by every series.

    Cities share weather regimes, so a date must not be train for one series and
    validation for another: that would leak across the split.
    """
    labels = pd.Series("train", index=df.index)
    day = df["Close_UTC"].dt.normalize()
    days = np.sort(day.unique())
    n = len(days)
    if n == 0:
        return labels
    val_start = days[min(int(round(n * fractions["train"])), n - 1)]
    vault_start = days[min(int(round(n * (fractions["train"] + fractions["validation"]))), n - 1)]
    labels[day >= val_start] = "validation"
    labels[day >= vault_start] = "vault"
    return labels


def add_features(raw: pd.DataFrame) -> pd.DataFrame:
    """Row and event-level features. Event features use every contract of the event at that lag."""
    df = raw.copy()
    df["series"] = df["Series_Ticker"]
    df["lag_hours"] = df["Lag_Hours"]
    df["strike_type"] = df["Strike_Type"]
    df["strike_group"] = np.where(df["Strike_Type"] == "between", "bracket", "threshold")
    df["month"] = df["Close_UTC"].dt.month
    df["dow"] = df["Close_UTC"].dt.dayofweek
    df["yes_ask"], df["yes_bid"] = df["Yes_Ask_Cents"], df["Yes_Bid_Cents"]
    df["spread"] = df["yes_ask"] - df["yes_bid"]
    df["yes_mid"] = (df["yes_ask"] + df["yes_bid"]) / 2.0
    df["quote_age_min"] = df["Quote_Age_Min"]
    df["vol_prior_60m"] = df["Vol_Prior_60m"]
    df["market_total_volume"] = pd.to_numeric(df["Market_Total_Volume"], errors="coerce")
    fl = pd.to_numeric(df["Floor_Strike"], errors="coerce")
    cp = pd.to_numeric(df["Cap_Strike"], errors="coerce")
    df["strike_center"] = np.where(df["Strike_Type"] == "between", (fl + cp) / 2.0, np.where(fl.notna(), fl, cp))
    key = ["Event_Ticker", "Lag_Hours"]
    g = df.groupby(key)
    df["evt_n"] = g["Market_Ticker"].transform("nunique")
    df["evt_sum_yes_ask"] = g["yes_ask"].transform("sum")
    df["evt_sum_yes_bid"] = g["yes_bid"].transform("sum")
    df["evt_overround"] = df["evt_sum_yes_ask"] - 100.0
    df["evt_yes_mid_rank"] = g["yes_mid"].rank(ascending=False, method="min")
    # how many contracts the event has in total, at ANY lag or quote quality (for basket completeness)
    df["evt_expected_n"] = df.groupby("Event_Ticker")["Market_Ticker"].transform("nunique")
    return df


def build_views(dataset: str = DATASET, series=None, state_dir: str = None) -> dict:
    """Write the split views. Only view_train.csv is meant for agents."""
    state_dir = state_dir or STATE_DIR
    os.makedirs(state_dir, exist_ok=True)
    series = series or DEFAULT_SERIES
    raw = load_dataset(dataset, series)
    raw = raw[raw["Strike_Type"].isin(["greater", "less", "between"])].reset_index(drop=True)
    df = add_features(add_blocks(raw))
    df["split"] = assign_three_way(df)
    meta = {"series": series, "built_from_rows": int(len(raw)), "splits": {}}
    for split, fname in (("train", "view_train.csv"), ("validation", "_validation.csv"), ("vault", "_vault.csv")):
        part = df[df["split"] == split]
        part.to_csv(os.path.join(state_dir, fname), index=False)
        meta["splits"][split] = {"rows": int(len(part)), "events": int(part["Event_Ticker"].nunique()),
                                 "first_close": str(part["Close_UTC"].min().date()),
                                 "last_close": str(part["Close_UTC"].max().date())}
    with open(os.path.join(state_dir, "views_meta.json"), "w") as f:
        json.dump(meta, f, indent=1)
    return meta


def load_split(split: str) -> pd.DataFrame:
    fname = {"train": "view_train.csv", "validation": "_validation.csv", "vault": "_vault.csv"}[split]
    df = pd.read_csv(path(fname))
    df["Close_UTC"] = pd.to_datetime(df["Close_UTC"], utc=True)
    return df


# ----------------------------------------------------------------------------
# Specs
# ----------------------------------------------------------------------------


def validate_spec(spec: dict) -> dict:
    """Return a normalized spec or raise HarnessError with a precise message."""
    if not isinstance(spec, dict):
        raise HarnessError("spec must be a JSON object")
    mode = spec.get("mode")
    if mode not in ("single", "basket"):
        raise HarnessError("mode must be 'single' or 'basket'")
    out = {"name": str(spec.get("name", ""))[:120], "rationale": str(spec.get("rationale", ""))[:2000], "mode": mode}
    if mode == "single":
        if spec.get("side") not in SIDES:
            raise HarnessError(f"side must be one of {sorted(SIDES)}")
        lo, hi = spec.get("ask_min"), spec.get("ask_max")
        if not (isinstance(lo, int) and isinstance(hi, int) and 1 <= lo <= hi <= 99):
            raise HarnessError("ask_min/ask_max must be integers with 1 <= ask_min <= ask_max <= 99")
        out.update(side=spec["side"], ask_min=lo, ask_max=hi)
    else:
        if spec.get("basket") not in BASKETS:
            raise HarnessError(f"basket must be one of {sorted(BASKETS)}")
        out.update(basket=spec["basket"])
    filters = spec.get("filters", [])
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS:
        raise HarnessError(f"filters must be a list of at most {MAX_FILTERS}")
    allowed = BASKET_FEATURES if mode == "basket" else set(FEATURES)
    norm = []
    for f in filters:
        feat, op, val = f.get("feature"), f.get("op"), f.get("value")
        if feat not in allowed:
            raise HarnessError(f"feature {feat!r} not allowed in {mode} mode; allowed: {sorted(allowed)}")
        if op not in OPS:
            raise HarnessError(f"op must be one of {sorted(OPS)}")
        if op == "between" and not (isinstance(val, list) and len(val) == 2):
            raise HarnessError("between needs value [low, high]")
        if op == "in" and not isinstance(val, list):
            raise HarnessError("in needs a list value")
        norm.append({"feature": feat, "op": op, "value": val})
    out["filters"] = norm
    return out


def spec_hash(spec: dict) -> str:
    """Hash of the semantic content only (name and rationale do not matter)."""
    s = validate_spec(spec)
    core = {k: v for k, v in s.items() if k not in ("name", "rationale")}
    core["filters"] = sorted(core["filters"], key=lambda f: json.dumps(f, sort_keys=True))
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:12]


def apply_filters(df: pd.DataFrame, filters: list) -> pd.DataFrame:
    mask = pd.Series(True, index=df.index)
    for f in filters:
        col, op, val = df[f["feature"]], f["op"], f["value"]
        if op == ">=":
            mask &= col >= val
        elif op == "<=":
            mask &= col <= val
        elif op == "==":
            mask &= col == val
        elif op == "between":
            mask &= col.between(val[0], val[1])
        else:
            mask &= col.isin(val)
    return df[mask]


# ----------------------------------------------------------------------------
# Evaluation
# ----------------------------------------------------------------------------


def quality_rows(df: pd.DataFrame) -> pd.DataFrame:
    """The same quote-quality rules as the main analysis; specs cannot loosen them."""
    return df[(df["quote_age_min"] <= MAX_QUOTE_AGE_MIN) & df["spread"].between(0, MAX_SPREAD_CENTS)]


def side_view(df: pd.DataFrame, side: str) -> pd.DataFrame:
    """Per-row ask paid, outcome and net PnL for buying `side` at the ask."""
    out = df.copy()
    no_ask = 100 - out["yes_bid"]
    if side == "yes":
        is_yes = pd.Series(True, index=out.index)
    elif side == "no":
        is_yes = pd.Series(False, index=out.index)
    else:
        fav_yes = out["yes_ask"] >= no_ask
        is_yes = fav_yes if side == "favorite" else ~fav_yes
    out["side_ask"] = np.where(is_yes, out["yes_ask"], no_ask)
    out["won"] = np.where(is_yes, out["Yes_Won"], 1 - out["Yes_Won"]).astype(int)
    out["net_pnl"] = np.where(out["won"] == 1, 100 - out["side_ask"], -out["side_ask"]) - fee_cents(out["side_ask"])
    return out


def basket_units(df: pd.DataFrame, basket: str) -> tuple:
    """One unit per COMPLETE event and lag. Returns (units, n_incomplete, n_non_partition)."""
    q = quality_rows(df)
    g = q.groupby(["Event_Ticker", "Lag_Hours"])
    legs = g["Market_Ticker"].nunique().rename("legs")
    units = g.agg(block=("Block", "first"), series=("series", "first"), lag_hours=("lag_hours", "first"),
                  month=("month", "first"), dow=("dow", "first"), expected=("evt_expected_n", "first"),
                  n_yes=("Yes_Won", "sum"), sum_yes_ask=("yes_ask", "sum"), sum_yes_bid=("yes_bid", "sum"),
                  fee_yes=("yes_ask", lambda s: float(fee_cents(s).sum())),
                  no_cost=("yes_bid", lambda s: float((100 - s).sum())),
                  fee_no=("yes_bid", lambda s: float(fee_cents(100 - s).sum()))).join(legs).reset_index()
    complete = units[units["legs"] == units["expected"]]
    n_incomplete = len(units) - len(complete)
    partition = complete[complete["n_yes"] == 1]
    n_non_partition = len(complete) - len(partition)
    u = partition.copy()
    u["evt_n"], u["evt_sum_yes_ask"], u["evt_sum_yes_bid"] = u["legs"], u["sum_yes_ask"], u["sum_yes_bid"]
    u["evt_overround"] = u["sum_yes_ask"] - 100.0
    if basket == "yes_all":
        u["net_pnl"] = 100.0 - u["sum_yes_ask"] - u["fee_yes"]
        u["cost"] = u["sum_yes_ask"]
    else:
        u["net_pnl"] = 100.0 * (u["legs"] - 1) - u["no_cost"] - u["fee_no"]
        u["cost"] = u["no_cost"]
    return u, n_incomplete, n_non_partition


def evaluate(df: pd.DataFrame, spec: dict, n_boot: int = N_BOOTSTRAP, seed: int = SEED) -> dict:
    """Evaluate a validated spec on one split's frame. Deterministic given the data and seed."""
    spec = validate_spec(spec)
    rng = np.random.default_rng(seed)
    notes = []
    if spec["mode"] == "single":
        rows = side_view(quality_rows(df), spec["side"])
        rows = rows[(rows["side_ask"] >= spec["ask_min"]) & (rows["side_ask"] <= spec["ask_max"])]
        rows = apply_filters(rows, spec["filters"])
        pnl, blocks, events = rows["net_pnl"], rows["Block"], rows["Event_Ticker"]
        won = rows["won"]
        rare = min(events[won == 1].nunique(), events[won == 0].nunique()) if len(rows) else 0
        extra = {"win_rate": float(won.mean()) if len(rows) else None,
                 "mean_ask": float(rows["side_ask"].mean()) if len(rows) else None}
    else:
        units, n_incomplete, n_non_part = basket_units(df, spec["basket"])
        units = apply_filters(units, spec["filters"])
        pnl, blocks, events = units["net_pnl"], units["block"], units["Event_Ticker"]
        rare = len(units)  # no win/loss asymmetry to protect against; a basket pays a known total
        extra = {"mean_cost": float(units["cost"].mean()) if len(units) else None,
                 "incomplete_events_skipped": int(n_incomplete), "non_partition_events_skipped": int(n_non_part)}
    out = {"n_units": int(len(pnl)), "n_events": int(events.nunique()), "n_blocks": int(blocks.nunique()),
           "rare_events": int(rare), **extra, "net_pnl": None, "ci_low": None, "ci_high": None,
           "p_one_sided": None, "mde_cents": None, "gate_ok": False, "gate_reasons": notes}
    reasons = []
    if out["n_events"] < MIN_EVENTS:
        reasons.append(f"events {out['n_events']} < {MIN_EVENTS}")
    if out["n_blocks"] < MIN_BLOCKS:
        reasons.append(f"blocks {out['n_blocks']} < {MIN_BLOCKS}")
    if out["rare_events"] < MIN_RARE_EVENTS:
        reasons.append(f"rarer outcome occurs in only {out['rare_events']} events < {MIN_RARE_EVENTS}")
    out["gate_reasons"] = reasons
    out["gate_ok"] = not reasons
    if len(pnl) >= 2 and blocks.nunique() >= 2:
        point, boots = cluster_bootstrap_mean(pnl.values, blocks.values, n_boot, rng)
        se = boots.std(ddof=1)
        out.update(net_pnl=float(point), ci_low=float(np.percentile(boots, 2.5)),
                   ci_high=float(np.percentile(boots, 97.5)), p_one_sided=float(one_sided_p(boots)),
                   mde_cents=float(MDE_Z * se))
    return out


# ----------------------------------------------------------------------------
# Ledger and the one-look rules
# ----------------------------------------------------------------------------


def ledger_read() -> list:
    if not os.path.exists(path("ledger.jsonl")):
        return []
    with open(path("ledger.jsonl")) as f:
        return [json.loads(line) for line in f if line.strip()]


def ledger_append(rec: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **rec}
    with open(path("ledger.jsonl"), "a") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n")


def alpha_vault() -> float:
    return ALPHA_TOTAL / N_VAULT_MAX


def vault_looks_used() -> int:
    return sum(1 for r in ledger_read() if r["kind"] == "vault")


def status() -> dict:
    led = ledger_read()
    success = [r for r in led if r["kind"] == "vault" and r.get("success")]
    return {
        "success": bool(success), "success_spec": success[0]["hash"] if success else None,
        "train_evals": sum(r["kind"] == "train" for r in led),
        "distinct_specs_explored": len({r["hash"] for r in led if "hash" in r}),
        "validation_looks": sum(r["kind"] == "validation" for r in led),
        "validations_passed": sum(r["kind"] == "validation" and r.get("passed") for r in led),
        "vault_looks_used": vault_looks_used(), "vault_looks_remaining": N_VAULT_MAX - vault_looks_used(),
        "alpha_per_vault_look": alpha_vault(),
    }


def eval_train(spec: dict) -> dict:
    spec = validate_spec(spec)
    h = spec_hash(spec)
    res = evaluate(load_split("train"), spec)
    ledger_append({"kind": "train", "hash": h, "name": spec["name"], "spec": spec, "result": res})
    return {"hash": h, "split": "train", **res}


def confirm_validation(spec: dict) -> dict:
    spec = validate_spec(spec)
    h = spec_hash(spec)
    if any(r["kind"] == "validation" and r["hash"] == h for r in ledger_read()):
        raise HarnessError(f"spec {h} already used its single validation look; a changed spec is a NEW hypothesis")
    res = evaluate(load_split("validation"), spec)
    passed = bool(res["gate_ok"] and res["net_pnl"] is not None and res["net_pnl"] > 0
                  and res["p_one_sided"] is not None and res["p_one_sided"] <= ALPHA_VALIDATION)
    ledger_append({"kind": "validation", "hash": h, "name": spec["name"], "spec": spec, "result": res, "passed": passed})
    return {"hash": h, "split": "validation", "passed": passed, "needed": f"p <= {ALPHA_VALIDATION}, net > 0, gates ok", **res}


def vault_test(spec: dict) -> dict:
    spec = validate_spec(spec)
    h = spec_hash(spec)
    led = ledger_read()
    if status()["success"]:
        raise HarnessError("the project already has a successful spec; the vault is closed")
    if not any(r["kind"] == "validation" and r["hash"] == h and r.get("passed") for r in led):
        raise HarnessError(f"spec {h} has not passed validation; no vault look allowed")
    if any(r["kind"] == "vault" and r["hash"] == h for r in led):
        raise HarnessError(f"spec {h} already used its single vault look")
    if vault_looks_used() >= N_VAULT_MAX:
        raise HarnessError(f"the vault budget of {N_VAULT_MAX} looks is exhausted")
    res = evaluate(load_split("vault"), spec)
    a = alpha_vault()
    success = bool(res["gate_ok"] and res["net_pnl"] is not None and res["net_pnl"] >= MIN_NET_CENTS
                   and res["p_one_sided"] is not None and res["p_one_sided"] <= a)
    ledger_append({"kind": "vault", "hash": h, "name": spec["name"], "spec": spec, "result": res,
                   "alpha": a, "success": success})
    return {"hash": h, "split": "vault", "success": success,
            "needed": f"p <= {a:.4f} (Bonferroni over {N_VAULT_MAX} looks), net >= {MIN_NET_CENTS}c, gates ok", **res}


def add_note(spec: dict, text: str) -> dict:
    h = spec_hash(spec)
    ledger_append({"kind": "note", "hash": h, "name": validate_spec(spec)["name"], "text": text[:4000]})
    return {"hash": h, "noted": True}


def history() -> list:
    """One row per hypothesis: how far it got, its key numbers, and the researcher's note."""
    rows = {}
    for r in ledger_read():
        h = r.get("hash")
        if not h:
            continue
        row = rows.setdefault(h, {"hash": h, "name": r.get("name"), "stage": "none", "train_evals": 0})
        if r["kind"] == "train":
            row["train_evals"] += 1
            row["train"] = _brief(r["result"])
            row["spec"] = r["spec"]
            row["stage"] = max(row["stage"], "train", key=_stage_rank)
        elif r["kind"] == "validation":
            row["validation"] = _brief(r["result"])
            row["validation_passed"] = r["passed"]
            row["stage"] = max(row["stage"], "validation", key=_stage_rank)
        elif r["kind"] == "vault":
            row["vault"] = _brief(r["result"])
            row["vault_success"] = r["success"]
            row["stage"] = "vault"
        elif r["kind"] == "note":
            row["note"] = r["text"]
    return list(rows.values())


def _stage_rank(s: str) -> int:
    return {"none": 0, "train": 1, "validation": 2, "vault": 3}[s]


def _brief(res: dict) -> dict:
    keys = ("n_events", "n_blocks", "win_rate", "mean_ask", "net_pnl", "ci_low", "ci_high", "p_one_sided",
            "mde_cents", "gate_ok", "gate_reasons")
    return {k: (round(res[k], 3) if isinstance(res.get(k), float) else res.get(k)) for k in keys if k in res}


def describe() -> dict:
    """Data dictionary and TRAIN-only summary for agents."""
    train = load_split("train")
    with open(path("views_meta.json")) as f:
        meta = json.load(f)
    return {
        "market": "Kalshi daily high-temperature markets. Each EVENT is one city-day; its contracts are mutually "
                  "exclusive and exhaustive temperature outcomes (bracket 'between' contracts plus 'greater'/'less' "
                  "tails). Exactly one contract per event resolves YES.",
        "series": meta["series"], "train_window": meta["splits"]["train"],
        "unit": "A row is one contract at one lag (hours before close). Quotes come from 1-minute candles: yes_ask, yes_bid.",
        "fees": "Taker fee per contract = 7*p*(1-p) cents (p = ask/100). Applied automatically.",
        "quality_rules": f"Rows need quote_age_min <= {MAX_QUOTE_AGE_MIN} and 0 <= spread <= {MAX_SPREAD_CENTS}. Not overridable.",
        "lags_hours_present": sorted(train["lag_hours"].unique().tolist()),
        "features": FEATURES, "basket_features": sorted(BASKET_FEATURES),
        "gates": {"min_events": MIN_EVENTS, "min_blocks": MIN_BLOCKS, "min_rarer_outcome_events": MIN_RARE_EVENTS,
                  "bootstrap": f"{BLOCK_DAYS}-day blocks of close dates"},
        "decision_rules": {"validation": f"p<={ALPHA_VALIDATION}, net>0 (one look per spec)",
                           "vault": f"p<={alpha_vault():.4f}, net>={MIN_NET_CENTS}c (one look per spec, {N_VAULT_MAX} looks total)"},
        "train_base_rates": {"rows": int(len(train)), "yes_rate": round(float(train["Yes_Won"].mean()), 4),
                             "mean_spread": round(float(train["spread"].mean()), 3)},
    }


def _load_spec(arg: str) -> dict:
    with open(arg) as f:
        return json.load(f)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build-views").add_argument("--series", default=",".join(DEFAULT_SERIES))
    for name in ("describe", "history", "status"):
        sub.add_parser(name)
    for name in ("eval-train", "confirm", "vault"):
        sub.add_parser(name).add_argument("spec")
    note = sub.add_parser("note")
    note.add_argument("spec")
    note.add_argument("--text", required=True)
    args = parser.parse_args()
    try:
        if args.cmd == "build-views":
            out = build_views(series=args.series.split(","))
        elif args.cmd == "describe":
            out = describe()
        elif args.cmd == "history":
            out = history()
        elif args.cmd == "status":
            out = status()
        elif args.cmd == "eval-train":
            out = eval_train(_load_spec(args.spec))
        elif args.cmd == "confirm":
            out = confirm_validation(_load_spec(args.spec))
        elif args.cmd == "vault":
            out = vault_test(_load_spec(args.spec))
        else:
            out = add_note(_load_spec(args.spec), args.text)
    except HarnessError as exc:
        print(json.dumps({"error": str(exc)}))
        raise SystemExit(2)
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
