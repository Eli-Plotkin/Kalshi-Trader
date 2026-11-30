"""Run the non-sports analysis and write a readable report.

Meant to be launched automatically once the dataset pull finishes. It checks
that the pull really completed (every expected series logged "done.") so a
crashed pull cannot masquerade as a final result, analyzes ONLY the completed
series (a half-pulled series would distort the train/holdout split), then writes:

  reports/nonsports_report_<YYYY-MM-DD>.md   full report
  reports/latest_summary.txt                 one line, safe to push to a phone

The reports/ directory is gitignored: results stay local.

Run:
  python misprice_discovery/report_nonsports.py --log <pull output file> --families weather,gas
  python misprice_discovery/report_nonsports.py --series KXHIGHNY,KXHIGHCHI --bootstrap 500   # quick look
"""

from __future__ import annotations

import argparse
import os
import re
from datetime import datetime, timezone

import pandas as pd

from analyze_nonsports import (
    BH_Q,
    BLOCK_DAYS,
    HOLDOUT_ALPHA,
    HOLDOUT_FRACTION,
    MAX_QUOTE_AGE_MIN,
    MAX_SPREAD_CENTS,
    MIN_BLOCKS_PER_CELL,
    MIN_EVENTS_PER_CELL,
    MIN_FAV_ASK,
    MIN_HOLDOUT_LOSS_EVENTS,
    MIN_LOSS_EVENTS,
    PRICE_BANDS,
    add_favorite,
    run_analysis,
)
from build_nonsports_research_dataset import DATASET_FILENAME, SERIES

DONE_PATTERN = re.compile(r"^\s+(\S+): done\.", re.MULTILINE)
UNDERPOWERED_MDE_CENTS = 1.0  # a cell that cannot detect a 1c edge cannot rule one out either


def completed_series(log_text: str) -> set:
    return set(DONE_PATTERN.findall(log_text))


def missing_series(log_text: str, expected=None) -> list:
    expected = [s.ticker for s in SERIES] if expected is None else list(expected)
    done = completed_series(log_text)
    return [t for t in expected if t not in done]


def expected_series(families=None) -> list:
    return [s.ticker for s in SERIES if families is None or s.family in families]


def md_table(df: pd.DataFrame, floatfmt: str = "{:.3f}") -> str:
    """Minimal GitHub-markdown table (avoids a tabulate dependency)."""
    if df.empty:
        return "_none_"
    cols = list(df.columns)

    def fmt(v):
        if isinstance(v, (float,)) and pd.notna(v):
            return floatfmt.format(v)
        return "" if pd.isna(v) else str(v)

    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    lines += ["| " + " | ".join(fmt(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines)


def headline(res: dict) -> tuple:
    """(status, sentence). status: EDGE / INCONCLUSIVE / NO_EDGE / NO_DATA."""
    if res is None:
        return "NO_DATA", "No cell had enough information to test."
    n_tested = len(res["train"])
    n_nom = len(res["nominated"])
    verdict = res["verdict"]
    n_pass = int(verdict["holdout_pass"].sum()) if not verdict.empty else 0
    n_incl = int((verdict["holdout_status"] == "INCONCLUSIVE").sum()) \
        if not verdict.empty and "holdout_status" in verdict else 0
    mde = ""
    if "mde_cents" in res["train"] and n_tested:
        mde = f" Median minimum detectable edge per cell: {res['train']['mde_cents'].median():.1f}c."
    if n_pass > 0:
        fams = sorted(verdict.loc[verdict["holdout_pass"], "family"].unique())
        return "EDGE", (f"{n_pass} of {n_tested} tested cells held up on the holdout "
                        f"(families: {', '.join(fams)}).{mde}")
    if n_incl > 0:
        return "INCONCLUSIVE", (f"{n_nom} cells were nominated on train; {n_incl} have too few holdout losses "
                                f"to judge, the rest failed.{mde}")
    if n_nom > 0:
        return "NO_EDGE", (f"{n_nom} of {n_tested} cells looked good in the train period, "
                           f"but none held up on the holdout.{mde}")
    return "NO_EDGE", f"None of {n_tested} tested cells survived the multiple-testing correction.{mde}"


def summary_line(status: str, sentence: str, incomplete: list) -> str:
    prefix = f"INCOMPLETE DATA ({len(incomplete)} series missing). " if incomplete else ""
    return f"Non-sports edge search [{status}]: {prefix}{sentence}"[:190]


def coverage_notes(res: dict, families_expected=None) -> list:
    """Data-gap bullets computed from what was actually analyzed."""
    notes = []
    df, raw = res["df"], res["raw"]

    per_series = df.groupby("Series_Ticker")["Close_UTC"].agg(["min", "max"])
    for ticker, r in per_series.iterrows():
        years = (r["max"] - r["min"]).days / 365.25
        notes.append(f"{ticker}: {years:.1f} years of history in the analyzed window.")
    hold = df[df["Split"] == "holdout"]
    if len(hold):
        notes.append(f"Holdout window: {hold['Close_UTC'].min().date()} to {hold['Close_UTC'].max().date()} "
                     f"({hold['Event_Ticker'].nunique()} events). One regime: a cell can pass or fail on it by luck of season.")

    fav = add_favorite(raw)
    fav = fav[(fav["Fav_Ask"] >= MIN_FAV_ASK) & (fav["Fav_Ask"] <= 99)]
    if len(fav):
        ok = ((fav["Quote_Age_Min"] <= MAX_QUOTE_AGE_MIN) & (fav["Spread"] >= 0) & (fav["Spread"] <= MAX_SPREAD_CENTS)).mean()
        notes.append(f"Selection: only {ok:.0%} of {MIN_FAV_ASK}c+ favorite snapshots pass the quote-age/spread filters. "
                     "Results describe liquid, actively quoted markets, not all markets.")

    untested = res["untested"]
    if len(untested):
        by = untested["reason"].value_counts().to_dict()
        notes.append(f"{len(untested)} grid cells had too little information to test ({by}). "
                     "Nothing can be concluded about them either way.")
    under = res["train"][res["train"]["mde_cents"] > UNDERPOWERED_MDE_CENTS] if len(res["train"]) else res["train"]
    if len(under):
        notes.append(f"{len(under)} of {len(res['train'])} tested cells are underpowered "
                     f"(minimum detectable edge > {UNDERPOWERED_MDE_CENTS:.0f}c): a 'no edge' result there means "
                     "'cannot see one', not 'there is none'.")
    if families_expected:
        absent = sorted(set(families_expected) - set(df["Family"].unique()))
        if absent:
            notes.append(f"Not analyzed (no complete data yet): {', '.join(absent)}.")
    return notes


def build_report(res, incomplete: list, today: str, excluded=None, families_expected=None) -> str:
    status, sentence = headline(res)
    out = [f"# Non-sports favorite-price edge search ({today})", ""]
    if incomplete:
        out += [f"> **INCOMPLETE DATA.** These series never logged `done.`: {', '.join(incomplete)}. "
                "Treat everything below as provisional.", ""]
    if excluded:
        out += [f"> Excluded from the analysis because the pull did not finish them: {', '.join(excluded)}.", ""]
    out += ["## Bottom line", "", f"**{status}.** {sentence}", ""]
    if res is None:
        return "\n".join(out) + "\n"

    out += ["## Data", "",
            f"- {res['n_raw']:,} raw snapshot rows; {res['n_filtered']:,} after filters "
            f"(quote age <= {MAX_QUOTE_AGE_MIN:g} min, spread <= {MAX_SPREAD_CENTS}c, "
            f"favorite-side ask {MIN_FAV_ASK}-99c).",
            "- Distinct events per family and split (holdout = most recent "
            f"{HOLDOUT_FRACTION:.0%} of each series' history):", "",
            md_table(res["events_by_split"].reset_index().rename(columns={"Family": "family"})), ""]

    per_series = (res["raw"].groupby("Series_Ticker")
                  .agg(rows=("Market_Ticker", "size"), markets=("Market_Ticker", "nunique"),
                       first_close=("Close_UTC", "min"), last_close=("Close_UTC", "max"))
                  .reset_index())
    for col in ("first_close", "last_close"):
        per_series[col] = per_series[col].dt.date.astype(str)
    out += ["Per series:", "", md_table(per_series), ""]

    out += ["## Method (fixed before looking at results)", "",
            "- Buy the favorite side at the ask at a fixed time before close; hold to settlement; "
            "subtract the Kalshi fee, 7*p*(1-p) cents per contract.",
            f"- Cells: family x lag x price band, bands {', '.join(f'{a}-{b}' if a != b else str(a) for a, b in PRICE_BANDS)}. "
            f"A cell is tested only with >= {MIN_EVENTS_PER_CELL} events, >= {MIN_BLOCKS_PER_CELL} blocks and "
            f">= {MIN_LOSS_EVENTS} events containing a loss.",
            f"- Confidence intervals resample {BLOCK_DAYS}-day blocks of close dates: contracts in an event, cities on "
            "the same day, and adjacent days are all correlated.",
            f"- Train cells are corrected with Benjamini-Hochberg (q={BH_Q}); survivors with positive net PnL are "
            f"nominated, then judged once on the holdout (one-sided p <= {HOLDOUT_ALPHA}, net PnL > 0, and at least "
            f"{MIN_HOLDOUT_LOSS_EVENTS} holdout events with a loss, else INCONCLUSIVE).",
            "- mde_cents = smallest true edge the cell could detect (80% power, one-sided 5%).", ""]

    cols = ["family", "lag_h", "band", "n_events", "loss_events", "win_rate", "breakeven_win_rate",
            "net_pnl", "ci_low", "ci_high", "mde_cents", "p_one_sided"]
    out += [f"## Train: {len(res['train'])} cells tested, {len(res['nominated'])} nominated", ""]
    out += ["Best 8 by net PnL (descriptive only; most will not survive correction). "
            "net_pnl is cents per contract after fees:", "",
            md_table(res["train"].sort_values("net_pnl", ascending=False).head(8)[cols]), ""]

    if len(res["untested"]):
        ucols = ["family", "lag_h", "band", "reason", "n_events", "loss_events", "loss_rate",
                 "loss_rate_upper95", "breakeven_loss_rate"]
        out += ["## Cells too thin to test", "",
                "These could not be tested honestly under the pre-registered minimums. `loss_rate_upper95` is a "
                "one-sided 95% upper bound on the loss rate, counting each event as one independent trial (conservative). "
                "Only if it is clearly below `breakeven_loss_rate` is a good-looking record evidence of an edge; "
                "otherwise a record like 'rarely lost' is consistent with no edge at all. "
                "More data (more cities, more history) is the legitimate way to get these over the minimums; "
                "loosening the minimums after seeing results is not.", "",
                md_table(res["untested"].sort_values(["family", "lag_h", "band"])[ucols]), ""]

    out += ["## Holdout verdict on nominated cells", ""]
    if res["verdict"].empty:
        out += ["No nominated cells, so nothing to validate.", ""]
    else:
        out += [md_table(res["verdict"]), ""]
        if not res["breakdown"].empty:
            out += ["Per-series consistency inside the nominated cells (descriptive):", "",
                    md_table(res["breakdown"]), ""]
    if len(res["stability"]):
        out += ["## Stability by year (best train cells and nominees; descriptive)", "",
                md_table(res["stability"]), ""]

    if res.get("null") is not None:
        nl = res["null"]
        out += ["## Machinery check (outcomes simulated at exactly break-even)", "",
                f"{len(nl)} simulations. Sims with at least one false nomination: {(nl['nominated'] > 0).mean():.0%} "
                f"(should be near or below {BH_Q:.0%}). Sims with a false holdout PASS: {(nl['holdout_pass'] > 0).mean():.0%} "
                "(should be ~0). Outcomes here are independent per row, so this validates the code, "
                "not robustness to real-world dependence.", ""]

    out += ["## Data gaps and limitations", ""]
    out += [f"- {n}" for n in coverage_notes(res, families_expected)]
    out += ["- Snapshot asks come from 1-minute candles, not order books: a historical ask is not a guaranteed fill, "
            "and depth/size capacity is unknown. A forward paper-trading period is required before real money.",
            "- Fees are the amortized per-contract average; a one-contract order rounds up to a whole cent.",
            "- No external benchmark: we cannot say whether any mispricing is explained by public forecasts (e.g. NWS "
            "for temperature). Such an edge could be forecast skill, not a market inefficiency.",
            "- Few cities so far: results are about those cities' markets, not 'weather' in general.", ""]
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", default=DATASET_FILENAME)
    parser.add_argument("--log", help="pull output file; used to verify every expected series finished")
    parser.add_argument("--families", help="comma list of expected families (default: all configured)")
    parser.add_argument("--series", help="analyze exactly these series (skips the log-based selection)")
    parser.add_argument("--bootstrap", type=int, default=5000)
    parser.add_argument("--null-sims", type=int, default=30)
    parser.add_argument("--out-dir", default="reports")
    args = parser.parse_args()

    families = {f.strip() for f in args.families.split(",")} if args.families else None
    expected = expected_series(families)
    incomplete, excluded, analyze = [], [], None
    if args.series:
        analyze = [s.strip() for s in args.series.split(",")]
    elif args.log:
        with open(args.log, errors="replace") as f:
            incomplete = missing_series(f.read(), expected)
        analyze = [t for t in expected if t not in incomplete]
        excluded = incomplete

    res = run_analysis(args.dataset, n_boot=args.bootstrap, series=analyze, null_sims=args.null_sims)
    status, sentence = headline(res)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    os.makedirs(args.out_dir, exist_ok=True)
    report_path = os.path.join(args.out_dir, f"nonsports_report_{today}.md")
    fams_for_gaps = sorted(families) if families else sorted({s.family for s in SERIES})
    with open(report_path, "w") as f:
        f.write(build_report(res, incomplete, today, excluded, fams_for_gaps))
    line = summary_line(status, sentence, incomplete)
    with open(os.path.join(args.out_dir, "latest_summary.txt"), "w") as f:
        f.write(line + "\n")
    print(line)
    print(f"Report: {os.path.abspath(report_path)}")


if __name__ == "__main__":
    main()
