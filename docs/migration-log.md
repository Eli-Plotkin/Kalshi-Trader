# Migration log: phase 1 (structure)

Branch `restructure`, started 2026-12-02 from `main` at `4468c61`. Spec:
[`repo-structure.md`](repo-structure.md), phase 1 only: the repo matches the target layout and
passes every rule, with behavior unchanged.

Each step appends a section below: what moved where, the commits, anything not done, and any rule
that blocked correct work (rule ID, file, why). The reviewer's findings follow each step.

## Not in phase 1

- CI module paths (`.github/workflows/ci.yml` is protected): a person updates them after phase 1.
- Phase 2 behavior changes: new ledger columns and `settlement_corrections`, runs config and the
  multi-run engine loop, the positions-and-intents strategy contract, C7 type checks, admin commands.

## Steps

### Step: 1 core

Moved:

- `kalshi_fee_cents` and `settlement_pnl_cents`: `nba_trading/ledger.py` -> `src/trader/core/fees.py`
  (unchanged code; `import math` went with them). `nba_trading/ledger.py`,
  `nba_trading/tests/test_ledger.py` and `nba_trading/tests/test_order_lifecycle.py` now import
  them from `trader.core.fees`. There were no other callers.
- Their two unit tests (`test_fee_matches_kalshi_formula_and_rounds_up`,
  `test_settlement_pnl_win_and_loss`): `nba_trading/tests/test_ledger.py` ->
  `src/trader/core/tests/test_fees.py` (with `tests/__init__.py`). Passing tests stay at 1,091.

Left alone, as instructed:

- `misprice_discovery/edge_validation.py::kalshi_fee_cents` (numpy, per contract, fractional
  cents): one user, moves with discovery in step 8.
- `get_implied_ask`: parses orderbook JSON, moves with the strategy in step 4.
- `misprice_discovery/build_nba_research_dataset.py::settlement_pnl_cents` (also imported by
  `build_multisport_research_dataset.py`) is a different function with the same name: one
  contract, no fee, research-dataset only. Not touched; it belongs to discovery (step 8), which
  should decide whether to rename it or build it on `trader.core.fees`.

Design choices: the module is `core/fees.py` (fee and settlement PnL math only), not a general
`math`/`utils` module. The functions keep their exact signatures and float-then-ceil rounding;
making the rounding fully integer would be a behavior change for phase 2 if wanted.

Commits:

- `change: put src/ on the path for the images and local runs`: from this step the old packages
  import `trader.*`, so `Dockerfile` and `Dockerfile.frontend` copy `src/` (minus its tests) and
  set `PYTHONPATH=/app/src:/app`, and the README setup exports `PYTHONPATH=src:.` for running
  the bot by hand. Without it the bot and dashboard images would fail at import. Not a move, so
  its own commit, made before the move so no commit leaves the images broken.
- `move: Kalshi fee and settlement PnL math into trader.core.fees`: the move above.
- `change: log step 1 core`: this entry.

Later: images were edited but not built (no Docker here); a person should build both once.
`docs/system-architecture.md` G11 names `settlement_pnl_cents` without a path, still accurate.
