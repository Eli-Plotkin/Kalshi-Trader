"""Exploratory calibration scan: where, if anywhere, are prices off?

This GENERATES hypotheses; it does not confirm them. It looks at BOTH sides of
every market (buy YES at the ask, buy NO at 100 - YES bid) across the whole
price range, split by lag and strike type, on the TRAIN period only. The
holdout is never read here, so any candidate this finds can still be confirmed
once on data the scan did not see (pre-register the candidate first).

Every comparison is counted and corrected (Benjamini-Hochberg over the whole
scan, two-sided), and intervals resample 7-day blocks like the main analysis.

Run:
  python misprice_discovery/explore_calibration.py --series KXHIGHNY,KXHIGHCHI
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from analyze_nonsports import (
    BH_Q,
    DATASET,
    MAX_QUOTE_AGE_MIN,
    MAX_SPREAD_CENTS,
    SEED,
    add_blocks,
    assign_split,
    benjamini_hochberg,
    cluster_bootstrap_mean,
    fee_cents,
    load_dataset,
)

BUCKETS = [(2, 9), (10, 19), (20, 34), (35, 49), (50, 64), (65, 79), (80, 89), (90, 94), (95, 98)]
MIN_EVENTS = 100
MIN_LOSS_OR_WIN_EVENTS = 20  # the rarer outcome must occur in this many events, else the bootstrap is meaningless


def strike_group(strike_type) -> str:
    return "bracket" if str(strike_type) == "between" else "threshold"


def both_sides(df: pd.DataFrame) -> pd.DataFrame:
    """Two candidate trades per snapshot row: buy YES at the ask, or buy NO at 100 - yes_bid."""
    base = df[(df["Quote_Age_Min"] <= MAX_QUOTE_AGE_MIN)
              & (df["Yes_Ask_Cents"] - df["Yes_Bid_Cents"]).between(0, MAX_SPREAD_CENTS)].copy()
    base["Strike_Group"] = base["Strike_Type"].map(strike_group)
    yes = base.assign(Side="yes", Ask=base["Yes_Ask_Cents"], Won=base["Yes_Won"])
    no = base.assign(Side="no", Ask=100 - base["Yes_Bid_Cents"], Won=1 - base["Yes_Won"])
    out = pd.concat([yes, no], ignore_index=True)
    out = out[(out["Ask"] >= 2) & (out["Ask"] <= 98)].copy()
    out["Net_PnL"] = np.where(out["Won"] == 1, 100 - out["Ask"], -out["Ask"]) - fee_cents(out["Ask"])
    return out


def scan(trades: pd.DataFrame, n_boot: int, rng) -> pd.DataFrame:
    rows = []
    for (family, lag, side, group), grp in trades.groupby(["Family", "Lag_Hours", "Side", "Strike_Group"]):
        for low, high in BUCKETS:
            cell = grp[(grp["Ask"] >= low) & (grp["Ask"] <= high)]
            n_events = cell["Event_Ticker"].nunique()
            if n_events < MIN_EVENTS:
                continue
            rare = min(cell["Won"].sum(), len(cell) - cell["Won"].sum())
            rare_events = cell.loc[cell["Won"] == (0 if cell["Won"].mean() > 0.5 else 1), "Event_Ticker"].nunique()
            if rare_events < MIN_LOSS_OR_WIN_EVENTS:
                continue
            point, boots = cluster_bootstrap_mean(cell["Net_PnL"].values, cell["Block"].values, n_boot, rng)
            p_hi = (np.sum(boots <= 0) + 1) / (n_boot + 1)
            p_lo = (np.sum(boots >= 0) + 1) / (n_boot + 1)
            mean_ask = cell["Ask"].mean()
            rows.append({
                "family": family, "lag_h": lag, "side": side, "strikes": group,
                "ask_band": f"{low}-{high}", "n_events": n_events, "rare_events": rare_events,
                "mean_ask": mean_ask, "win_rate": cell["Won"].mean(),
                "breakeven_win": (mean_ask + fee_cents(cell["Ask"]).mean()) / 100.0,
                "net_pnl": point, "ci_low": np.percentile(boots, 2.5), "ci_high": np.percentile(boots, 97.5),
                "p_two_sided": min(1.0, 2 * min(p_hi, p_lo)),
            })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", default=DATASET if False else "kalshi_nonsports_research_dataset.csv")
    parser.add_argument("--series", required=True, help="comma list of COMPLETED series")
    parser.add_argument("--bootstrap", type=int, default=2000)
    parser.add_argument("--out", default="reports/explore_calibration_train.csv")
    args = parser.parse_args()
    rng = np.random.default_rng(SEED)

    raw = load_dataset(args.dataset, [s.strip() for s in args.series.split(",")])
    df = assign_split(add_blocks(raw))
    train = df[df["Split"] == "train"]  # the holdout is deliberately never touched
    print(f"{len(raw):,} rows; scanning TRAIN only: {len(train):,} rows, "
          f"{train['Event_Ticker'].nunique()} events ({train['Close_UTC'].min().date()} to {train['Close_UTC'].max().date()})")

    res = scan(both_sides(train), args.bootstrap, rng)
    res["bh_discovery"] = benjamini_hochberg(res["p_two_sided"].values, BH_Q)
    res.to_csv(args.out, index=False)
    print(f"{len(res)} cells scanned (family x lag x side x strike-type x price bucket); "
          f"{int(res['bh_discovery'].sum())} pass BH q={BH_Q} (two-sided)\n")
    show = ["lag_h", "side", "strikes", "ask_band", "n_events", "win_rate", "breakeven_win", "net_pnl", "ci_low", "ci_high"]
    sig = res[res["bh_discovery"]].sort_values("net_pnl", ascending=False)
    print("SIGNIFICANT AFTER CORRECTION, positive net PnL (buying here made money):")
    print(sig[sig["net_pnl"] > 0][show].round(3).to_string(index=False) or "  none")
    print("\nSIGNIFICANT AFTER CORRECTION, negative net PnL (buying here lost money; mirror trade is the hypothesis):")
    print(sig[sig["net_pnl"] <= 0][show].round(3).to_string(index=False) or "  none")
    print("\nLargest positive net PnL overall (descriptive; may not survive correction):")
    print(res.sort_values("net_pnl", ascending=False).head(8)[show + ["p_two_sided"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()
