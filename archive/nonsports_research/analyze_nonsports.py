"""Calibration analysis for the non-sports dataset: is the favorite side
(priced 85c+) of any family/lag/band systematically underpriced, net of fees?

The grid and the decision rules are fixed up front (constants below) so a few
lucky cells cannot be mistaken for an edge:

  test level   family x lag x price band   (series-level numbers are descriptive only)
  filters      quote age <= MAX_QUOTE_AGE_MIN, spread <= MAX_SPREAD_CENTS,
               favorite-side ask in [MIN_FAV_ASK, 99]
  metric       mean net PnL per contract, cents, after the Kalshi fee
  uncertainty  bootstrap over BLOCK_DAYS-day blocks of consecutive close dates.
               Contracts in one event are perfectly correlated, cities share
               weather regimes, and adjacent days are autocorrelated, so the
               resampling unit is a block of days, not a contract or an event.
  min. info    a cell needs MIN_EVENTS_PER_CELL events, MIN_BLOCKS_PER_CELL
               blocks AND MIN_LOSS_EVENTS events containing a loss. With almost
               no losses the bootstrap collapses to a point and "never lost"
               looks like certainty; such cells are NOT tested, only reported
               with a rule-of-three upper bound on the loss rate.
  multiplicity Benjamini-Hochberg over every tested cell.
  validation   cells that survive on the TRAIN period (older part of each
               series' history) are judged on the HOLDOUT (most recent part).
               Holdout is the pass/fail test; train only nominates. A holdout
               with fewer than MIN_HOLDOUT_LOSS_EVENTS losses is INCONCLUSIVE.
  power        every tested cell reports its minimum detectable edge (80%
               power, one-sided 5%), so "no edge found" can be told apart from
               "could not have seen one".
  machinery    --null-sims runs the whole pipeline on outcomes simulated at
               exactly break-even; false nominations must stay near or below
               the BH level.

Strategy under test: buy the favorite side at the ask at the snapshot, hold to
settlement. +(100 - ask) if it wins, -ask if it loses, minus the fee.

Run:
  python misprice_discovery/analyze_nonsports.py
  python misprice_discovery/analyze_nonsports.py --series KXHIGHNY,KXHIGHCHI --null-sims 30
Outputs (gitignored): nonsports_cells.csv, nonsports_series_breakdown.csv
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

DATASET = "kalshi_nonsports_research_dataset.csv"

# --- Pre-registered grid and decision rules ------------------------------------
MAX_QUOTE_AGE_MIN = 30.0
MAX_SPREAD_CENTS = 5
MIN_FAV_ASK = 85
PRICE_BANDS = [(85, 89), (90, 92), (93, 95), (96, 98), (99, 99)]
HOLDOUT_FRACTION = 0.30
MIN_EVENTS_PER_CELL = 100
MIN_BLOCKS_PER_CELL = 30
MIN_LOSS_EVENTS = 20
MIN_HOLDOUT_LOSS_EVENTS = 10
BLOCK_DAYS = 7
BH_Q = 0.10  # false discovery rate for train nominations
HOLDOUT_ALPHA = 0.05  # one-sided, per surviving cell
MDE_Z = 1.645 + 0.842  # one-sided 5% test at 80% power
N_BOOTSTRAP = 5000
BOOTSTRAP_CHUNK = 500
SEED = 20260505
CELL_KEY = ["family", "lag_h", "band"]


# ----------------------------------------------------------------------------
# Pure helpers (unit-tested)
# ----------------------------------------------------------------------------


def fee_cents(ask_cents, multiplier=1.0):
    """Kalshi quadratic taker fee per contract, in cents, not rounded up.

    fee = 0.07 * multiplier * P * (1 - P) dollars with P = ask / 100. A single
    contract is rounded up to a whole cent in practice; at realistic order
    sizes the rounding amortizes away, so this is the per-contract average.
    """
    p = np.asarray(ask_cents, dtype=float) / 100.0
    return 7.0 * multiplier * p * (1.0 - p)


def load_dataset(path, series=None):
    df = pd.read_csv(path)
    if series:
        df = df[df["Series_Ticker"].isin(series)]
    for col in ("Yes_Ask_Cents", "Yes_Bid_Cents", "Quote_Age_Min", "Vol_Prior_60m", "Lag_Hours", "Yes_Won"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["Close_UTC"] = pd.to_datetime(df["Close_UTC"], utc=True, format="ISO8601", errors="coerce")
    return df.dropna(subset=["Yes_Ask_Cents", "Yes_Bid_Cents", "Yes_Won", "Close_UTC", "Lag_Hours"])


def add_favorite(df):
    """Attach favorite side, its ask, its outcome, and gross/net PnL per contract."""
    out = df.copy()
    out["Spread"] = out["Yes_Ask_Cents"] - out["Yes_Bid_Cents"]
    no_ask = 100 - out["Yes_Bid_Cents"]
    yes_is_fav = out["Yes_Ask_Cents"] >= no_ask
    out["Fav_Side"] = np.where(yes_is_fav, "yes", "no")
    out["Fav_Ask"] = np.where(yes_is_fav, out["Yes_Ask_Cents"], no_ask)
    out["Fav_Won"] = np.where(yes_is_fav, out["Yes_Won"], 1 - out["Yes_Won"]).astype(int)
    return with_pnl(out)


def with_pnl(df):
    """(Re)compute PnL columns from Fav_Ask / Fav_Won."""
    out = df.copy()
    out["Gross_PnL"] = np.where(out["Fav_Won"] == 1, 100 - out["Fav_Ask"], -out["Fav_Ask"])
    out["Net_PnL"] = out["Gross_PnL"] - fee_cents(out["Fav_Ask"])
    return out


def apply_filters(df):
    """The pre-registered quote-quality and price filters."""
    keep = (
        (df["Quote_Age_Min"] <= MAX_QUOTE_AGE_MIN)
        & (df["Spread"] >= 0)
        & (df["Spread"] <= MAX_SPREAD_CENTS)
        & (df["Fav_Ask"] >= MIN_FAV_ASK)
        & (df["Fav_Ask"] <= 99)
    )
    return df[keep].copy()


def add_blocks(df, block_days=BLOCK_DAYS):
    """Label each row with its block of `block_days` consecutive UTC close dates."""
    out = df.copy()
    days = (out["Close_UTC"].dt.normalize() - pd.Timestamp("1970-01-01", tz="UTC")).dt.days
    out["Block"] = days // block_days
    return out


def assign_split(df, holdout_fraction=HOLDOUT_FRACTION):
    """Per series: the most recent `holdout_fraction` of distinct close dates is holdout."""
    out = df.copy()
    out["Split"] = "train"
    for _, grp in out.groupby("Series_Ticker"):
        days = np.sort(grp["Close_UTC"].dt.normalize().unique())
        if len(days) == 0:
            continue
        cut_index = int(np.floor(len(days) * (1 - holdout_fraction)))
        cutoff = days[min(cut_index, len(days) - 1)]
        recent = grp.index[grp["Close_UTC"].dt.normalize() >= cutoff]
        out.loc[recent, "Split"] = "holdout"
    return out


def cluster_bootstrap_mean(values, clusters, n_boot, rng):
    """Mean of `values` with its bootstrap distribution, resampling whole clusters.

    Returns (point_estimate, boot_means). Each cluster contributes its summed
    value and its count, so the resampled mean stays a per-contract average.
    """
    values = np.asarray(values, dtype=float)
    codes, _ = pd.factorize(np.asarray(clusters))
    n_clusters = codes.max() + 1
    sums = np.bincount(codes, weights=values, minlength=n_clusters)
    counts = np.bincount(codes, minlength=n_clusters).astype(float)
    point = values.mean()
    boots = np.empty(n_boot)
    for start in range(0, n_boot, BOOTSTRAP_CHUNK):
        size = min(BOOTSTRAP_CHUNK, n_boot - start)
        idx = rng.integers(0, n_clusters, size=(size, n_clusters))
        boots[start:start + size] = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return point, boots


def one_sided_p(boot_means):
    """P(mean <= 0) under the bootstrap, with a +1 so p is never exactly 0."""
    return (np.sum(boot_means <= 0) + 1) / (len(boot_means) + 1)


def benjamini_hochberg(pvalues, q):
    """Boolean mask of discoveries at false-discovery rate q."""
    p = np.asarray(pvalues, dtype=float)
    n = len(p)
    if n == 0:
        return np.zeros(0, dtype=bool)
    order = np.argsort(p)
    thresholds = q * (np.arange(1, n + 1) / n)
    passed = p[order] <= thresholds
    keep = np.zeros(n, dtype=bool)
    if passed.any():
        keep[order[: np.max(np.nonzero(passed)[0]) + 1]] = True
    return keep


def band_label(low, high):
    return f"{low}" if low == high else f"{low}-{high}"


def loss_rate_upper_bound(p_obs, n_eff, z=1.645):
    """One-sided 95% Wilson upper bound on a loss rate seen as `p_obs` in `n_eff` independent trials.

    Valid with or without observed losses (with none it is close to the rule of
    three, 3/n). Callers pass the number of EVENTS as n_eff: contracts inside an
    event are perfectly correlated, so events are the conservative trial count.
    """
    n = max(float(n_eff), 1.0)
    p = min(max(float(p_obs), 0.0), 1.0)
    denom = 1.0 + z * z / n
    center = p + z * z / (2.0 * n)
    half = z * np.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n))
    return min(1.0, (center + half) / denom)


def holdout_status(n_events, loss_events, net_pnl, p_one_sided):
    """PASS / FAIL / INCONCLUSIVE / NO_HOLDOUT_DATA for one nominated cell."""
    if n_events is None or pd.isna(n_events) or n_events == 0:
        return "NO_HOLDOUT_DATA"
    if loss_events < MIN_HOLDOUT_LOSS_EVENTS:
        return "INCONCLUSIVE"  # too few losses for the bootstrap to mean anything
    return "PASS" if (net_pnl > 0 and p_one_sided <= HOLDOUT_ALPHA) else "FAIL"


def cell_counts(cell):
    """Information content of a cell: how many independent-ish units and losses."""
    lost = cell[cell["Fav_Won"] == 0]
    mean_ask = cell["Fav_Ask"].mean()
    return {
        "n_rows": len(cell),
        "n_events": cell["Event_Ticker"].nunique(),
        "n_blocks": cell["Block"].nunique(),
        "n_losses": len(lost),
        "loss_events": lost["Event_Ticker"].nunique(),
        "win_rate": cell["Fav_Won"].mean(),
        "mean_ask": mean_ask,
        "breakeven_win_rate": (mean_ask + fee_cents(cell["Fav_Ask"]).mean()) / 100.0,
    }


def evaluate_cell(cell, n_boot, rng):
    """Counts plus the block-clustered bootstrap for one cell of rows."""
    point, boots = cluster_bootstrap_mean(cell["Net_PnL"].values, cell["Block"].values, n_boot, rng)
    se = boots.std(ddof=1)
    return {
        **cell_counts(cell),
        "net_pnl": point,
        "ci_low": np.percentile(boots, 2.5),
        "ci_high": np.percentile(boots, 97.5),
        "se": se,
        "mde_cents": MDE_Z * se,
        "p_one_sided": one_sided_p(boots),
    }


# ----------------------------------------------------------------------------
# Grid
# ----------------------------------------------------------------------------


def iter_cells(df):
    """Yield (family, lag, low, high, rows) for every grid cell with any rows."""
    for (family, lag), grp in df.groupby(["Family", "Lag_Hours"]):
        for low, high in PRICE_BANDS:
            cell = grp[(grp["Fav_Ask"] >= low) & (grp["Fav_Ask"] <= high)]
            if len(cell):
                yield family, lag, low, high, cell


def untested_reason(counts, min_events, min_blocks, min_loss_events):
    if counts["n_events"] < min_events:
        return "few_events"
    if counts["n_blocks"] < min_blocks:
        return "few_blocks"
    if counts["loss_events"] < min_loss_events:
        return "few_losses"
    return None


def run_grid(df, split, n_boot, rng, min_events=MIN_EVENTS_PER_CELL, min_blocks=MIN_BLOCKS_PER_CELL,
             min_loss_events=MIN_LOSS_EVENTS, only=None):
    """Evaluate grid cells on one split. Returns (tested, untested) DataFrames.

    `only` restricts to a set of (family, lag, band) keys (used for the holdout,
    where just the nominated cells are judged).
    """
    tested, untested = [], []
    for family, lag, low, high, cell in iter_cells(df[df["Split"] == split]):
        band = band_label(low, high)
        if only is not None and (family, lag, band) not in only:
            continue
        counts = cell_counts(cell)
        head = {"family": family, "lag_h": lag, "band": band, "band_low": low, "band_high": high, "split": split}
        reason = untested_reason(counts, min_events, min_blocks, min_loss_events)
        if reason:
            loss_rate = 1.0 - counts["win_rate"]
            untested.append({**head, **counts, "reason": reason,
                             "loss_rate": loss_rate,
                             "loss_rate_upper95": loss_rate_upper_bound(loss_rate, counts["n_events"]),
                             "breakeven_loss_rate": 1.0 - counts["breakeven_win_rate"]})
        else:
            tested.append({**head, **evaluate_cell(cell, n_boot, rng)})
    return pd.DataFrame(tested), pd.DataFrame(untested)


def series_breakdown(df, nominated):
    """Descriptive only: does each series in a nominated cell agree on the sign?"""
    rows = []
    for _, cell in nominated.iterrows():
        sel = df[(df["Family"] == cell["family"]) & (df["Lag_Hours"] == cell["lag_h"])
                 & (df["Fav_Ask"] >= cell["band_low"]) & (df["Fav_Ask"] <= cell["band_high"])]
        for (series, split), grp in sel.groupby(["Series_Ticker", "Split"]):
            rows.append({"family": cell["family"], "lag_h": cell["lag_h"], "band": cell["band"],
                         "series": series, "split": split, "n_rows": len(grp),
                         "n_events": grp["Event_Ticker"].nunique(),
                         "win_rate": grp["Fav_Won"].mean(), "mean_ask": grp["Fav_Ask"].mean(),
                         "net_pnl": grp["Net_PnL"].mean()})
    return pd.DataFrame(rows)


def yearly_stability(df, cells):
    """Descriptive: net PnL by calendar year for the given cells (is it one lucky year?)."""
    rows = []
    for _, cell in cells.iterrows():
        sel = df[(df["Family"] == cell["family"]) & (df["Lag_Hours"] == cell["lag_h"])
                 & (df["Fav_Ask"] >= cell["band_low"]) & (df["Fav_Ask"] <= cell["band_high"])]
        for year, grp in sel.groupby(sel["Close_UTC"].dt.year):
            rows.append({"family": cell["family"], "lag_h": cell["lag_h"], "band": cell["band"],
                         "year": int(year), "n_events": grp["Event_Ticker"].nunique(),
                         "n_losses": int((grp["Fav_Won"] == 0).sum()),
                         "win_rate": grp["Fav_Won"].mean(), "net_pnl": grp["Net_PnL"].mean()})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
# Pipeline
# ----------------------------------------------------------------------------


def analyze_frame(df, n_boot, rng, min_events=MIN_EVENTS_PER_CELL):
    """Train grid -> BH nominations -> holdout verdicts, on a prepared frame."""
    train, untested = run_grid(df, "train", n_boot, rng, min_events=min_events)
    if train.empty:
        return {"train": train, "untested": untested, "holdout": pd.DataFrame(),
                "nominated": train, "verdict": pd.DataFrame(), "breakdown": pd.DataFrame()}
    train["bh_discovery"] = benjamini_hochberg(train["p_one_sided"].values, BH_Q)
    nominated = train[train["bh_discovery"] & (train["net_pnl"] > 0)]

    hold_cols = ["n_events", "loss_events", "win_rate", "net_pnl", "ci_low", "ci_high", "mde_cents", "p_one_sided"]
    verdict, holdout = pd.DataFrame(), pd.DataFrame()
    if not nominated.empty:
        keys = {(r.family, r.lag_h, r.band) for r in nominated.itertuples()}
        holdout, _ = run_grid(df, "holdout", n_boot, rng, min_events=0, min_blocks=0, min_loss_events=0, only=keys)
        if holdout.empty:  # nominated on train but no holdout rows at all
            holdout = pd.DataFrame(columns=CELL_KEY + hold_cols)
        verdict = nominated[CELL_KEY + ["n_events", "loss_events", "win_rate", "mean_ask", "net_pnl",
                                        "ci_low", "ci_high"]].merge(
            holdout[CELL_KEY + hold_cols], on=CELL_KEY, how="left", suffixes=("_train", "_hold"))
        verdict["holdout_status"] = [
            holdout_status(r.n_events_hold, r.loss_events_hold, r.net_pnl_hold, r.p_one_sided)
            for r in verdict.itertuples()]
        verdict["holdout_pass"] = verdict["holdout_status"] == "PASS"
    return {
        "train": train, "untested": untested, "holdout": holdout, "nominated": nominated, "verdict": verdict,
        "breakdown": series_breakdown(df, nominated) if not nominated.empty else pd.DataFrame(),
    }


def simulate_break_even(df, rng):
    """Resample outcomes so every row wins with exactly its break-even probability."""
    out = df.copy()
    p = np.clip((out["Fav_Ask"].values + fee_cents(out["Fav_Ask"].values)) / 100.0, 0.0, 0.9999)
    out["Fav_Won"] = (rng.random(len(out)) < p).astype(int)
    return with_pnl(out)


def null_check(df, n_sims, n_boot, rng):
    """Run the whole pipeline on break-even outcomes: how often does it invent an edge?

    Outcomes are independent per row, so this validates the bootstrap / BH / holdout
    code, not robustness to real-world dependence (the block bootstrap handles that).
    """
    rows = []
    for _ in range(n_sims):
        res = analyze_frame(simulate_break_even(df, rng), n_boot, rng)
        n_pass = int(res["verdict"]["holdout_pass"].sum()) if not res["verdict"].empty else 0
        rows.append({"tested": len(res["train"]), "nominated": len(res["nominated"]), "holdout_pass": n_pass})
    return pd.DataFrame(rows)


def prepare(raw):
    return add_blocks(assign_split(apply_filters(add_favorite(raw))))


def run_analysis(path, n_boot=N_BOOTSTRAP, min_events=MIN_EVENTS_PER_CELL, seed=SEED, series=None, null_sims=0):
    """Full pipeline. Returns a dict of tables, or None when no cell is testable on train."""
    rng = np.random.default_rng(seed)
    raw = load_dataset(path, series)
    df = prepare(raw)
    res = analyze_frame(df, n_boot, rng, min_events)
    if res["train"].empty:
        return None
    res.update({
        "raw": raw, "df": df, "n_raw": len(raw), "n_filtered": len(df),
        "events_by_split": df.groupby(["Family", "Split"])["Event_Ticker"].nunique().unstack().fillna(0).astype(int),
        "stability": yearly_stability(df, pd.concat([res["nominated"], res["train"].sort_values("net_pnl", ascending=False).head(5)])
                                      .drop_duplicates(subset=CELL_KEY)),
        "null": null_check(df, null_sims, min(n_boot, 300), rng) if null_sims else None,
    })
    return res


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", default=DATASET)
    parser.add_argument("--series", help="comma list; analyze only these (use COMPLETED series)")
    parser.add_argument("--bootstrap", type=int, default=N_BOOTSTRAP)
    parser.add_argument("--min-events", type=int, default=MIN_EVENTS_PER_CELL)
    parser.add_argument("--null-sims", type=int, default=0)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--cells-out", default="nonsports_cells.csv")
    parser.add_argument("--breakdown-out", default="nonsports_series_breakdown.csv")
    args = parser.parse_args()

    series = [s.strip() for s in args.series.split(",")] if args.series else None
    res = run_analysis(args.dataset, args.bootstrap, args.min_events, args.seed, series, args.null_sims)
    if res is None:
        raise SystemExit("No cell has enough information to test on the train split.")
    print(f"{res['n_raw']:,} raw rows -> {res['n_filtered']:,} after filters "
          f"(quote age <= {MAX_QUOTE_AGE_MIN:g}m, spread <= {MAX_SPREAD_CENTS}c, favorite ask {MIN_FAV_ASK}-99)")
    print(res["events_by_split"].rename_axis(None).to_string(), "\n  ^ distinct events per family and split\n")
    train, untested, verdict = res["train"], res["untested"], res["verdict"]
    print(f"TRAIN: {len(train)} cells tested, {len(res['nominated'])} nominated, {len(untested)} untestable "
          f"(BH q={BH_Q}, net PnL > 0)\n")
    if not verdict.empty:
        print("NOMINATED CELLS, JUDGED ON HOLDOUT (net cents per contract):")
        print(verdict.round(3).to_string(index=False))
    else:
        print("No train-period cell survived the multiple-testing correction.")
    if not untested.empty:
        print("\nCELLS TOO THIN TO TEST (reason, events, losses, loss-rate bound vs break-even):")
        cols = CELL_KEY + ["reason", "n_events", "loss_events", "loss_rate", "loss_rate_upper95", "breakeven_loss_rate"]
        print(untested[cols].round(3).to_string(index=False))
    if res["null"] is not None:
        n = len(res["null"])
        print(f"\nNULL CHECK ({n} sims at break-even): mean nominations/sim "
              f"{res['null']['nominated'].mean():.2f}, sims with >=1 nomination "
              f"{(res['null']['nominated'] > 0).mean():.0%} (expect <= ~{BH_Q:.0%}), "
              f"sims with a holdout PASS {(res['null']['holdout_pass'] > 0).mean():.0%}")

    pd.concat([train, res["holdout"]], ignore_index=True).to_csv(args.cells_out, index=False)
    if not res["breakdown"].empty:
        res["breakdown"].to_csv(args.breakdown_out, index=False)
    print(f"\nWrote {args.cells_out}")
    print("\nTop 10 train cells by net PnL (descriptive; not all survive correction):")
    cols = CELL_KEY + ["n_events", "loss_events", "win_rate", "breakeven_win_rate", "net_pnl", "ci_low", "ci_high",
                       "mde_cents", "p_one_sided", "bh_discovery"]
    print(train.sort_values("net_pnl", ascending=False).head(10)[cols].round(3).to_string(index=False))


if __name__ == "__main__":
    main()
