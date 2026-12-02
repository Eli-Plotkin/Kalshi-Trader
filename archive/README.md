# archive/

Retired experiments that are half-built but may be worth reusing. Nothing here is tested
(the root `conftest.py` skips this directory), shipped in an image (`.dockerignore`), or kept
working. Imports point at the packages' old locations, so to revive something, move it back
to the repo root first.

| Directory | What it was | What might be reusable |
| --- | --- | --- |
| `agent_trader/` | LLM trader: triage, research plan, research, then a decision, logged to SQLite. Paused May 2026. See its `README.md`. | The research cascade, as a source of news or injury signals for a code-owned strategy. |
| `autoresearch/` | A loop of LLM agents (hypothesis, research, governance) driving a fixed statistics harness. | `harness.py`'s rules: train/validation/vault splits by time, one look at validation and vault per spec, a fixed vault budget with a Bonferroni threshold, an append-only ledger of every evaluation. |
| `sportsbook_sourced/` | Scanner pricing Kalshi NBA/NFL winner markets against de-margined sportsbook odds, with paper fills and its own SQLite database. Paper-only; archived 2026-12-01. See its `README.md`. | The odds client and de-vig/fair-price math (`odds.py`, `pricing.py`), the market-to-event mapper, if a sportsbook-anchored strategy is revived. |
| `nonsports_research/` | Kalshi weather and gas markets: dataset builder, calibration analysis, report, series screens. | Datasets sampled at fixed times before close; analysis with block bootstrap and Benjamini-Hochberg correction; the event-homogeneity screen (works on any series); the series screen (built for non-sports series, so its category filter needs flipping). |

Data and results from these experiments were deleted. The builders can recreate the data.
