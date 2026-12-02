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

### Step: 2 kalshi

Moved (`kalshi/client.py` is deleted; every unit moved unchanged, checked by H3):

- `src/trader/kalshi/session.py` (package root): `estimate_clock_skew`, `MAX_RETRY_AFTER_SECONDS`,
  the skew constants, `MAX_PAGES`, `PAGE_LIMIT` and `KalshiSession` (constructor with the HTTP
  session, GET-only retries and key loading; `clock_skew_seconds`; `_sign_request`; the signed-GET
  helpers `_get_json` and `_get_paginated`).
- `src/trader/kalshi/convert.py` (package root): the tolerant parsers (`_dec`, `_cents`, `_count`,
  `_unix_ts`, ...) and `normalize_order/fill/position/settlement`. Pure.
- `src/trader/kalshi/read/__init__.py`: `ORDER_STATUSES` and `KalshiReader(KalshiSession)`, every
  read-only endpoint (including `get_order_status`, which is a GET).
- `src/trader/kalshi/trade/__init__.py`: `KalshiClient(KalshiReader)`, adding `_to_v2_leg`,
  `place_limit_order` and `cancel_order`.
- Tests: `kalshi/tests/test_client.py` and `test_reconciliation_endpoints.py` ->
  `src/trader/kalshi/tests/` (with `__init__.py`). Passing tests stay at 1,091.
- Importers: `nba_trading/main.py` and `kalshi/preflight.py` import `KalshiClient` from
  `trader.kalshi.trade`; `nba_trading/tests/test_review_fixes.py` takes `MAX_RETRY_AFTER_SECONDS`
  from `trader.kalshi.session`; `nba_trading/tests/test_dashboard_remote.py` blocks
  `trader.kalshi` where it blocked `kalshi.client` (see the review fix below: the submodules
  are now blocked by name too).

Left in place, as instructed: `kalshi/config.py` (reads the environment), `kalshi/preflight.py` and
its test `kalshi/tests/test_preflight.py` (it imports `kalshi.preflight`, so it cannot live in
`trader.kalshi`). All move to the engine in step 5. Nothing in `trader.kalshi` reads the
environment (D1): `base_url`, `key_id` and `key_file_path` are constructor arguments, as before.

Design choices:

- One object still reads and trades: `KalshiClient` in `trade` inherits `KalshiReader`, which
  inherits `KalshiSession`. It keeps its name, constructor and every method, so callers changed
  only their import. Code that must not trade (discovery, step 8) can use `KalshiReader`, which
  has no order methods; A9 keeps `read` from importing `trade`.
- The trading class is still called `KalshiClient` rather than e.g. `KalshiTrader`, because
  renaming would touch every caller and test for no behavior gain. The engine step may rename it.
- The root is split into `session` (I/O plumbing) and `convert` (pure JSON conversions) rather
  than one fat `__init__.py`. `_get_json`/`_get_paginated` sit in `KalshiSession` as shared
  signed-GET plumbing; only reads use them today.
- The classes go in the `read`/`trade` package `__init__.py` files so the import paths are
  `trader.kalshi.read.KalshiReader` and `trader.kalshi.trade.KalshiClient`.
- Converting Kalshi JSON into `core` types (spec) is not done: the client returns the same dicts
  as before. That is a behavior change for phase 2.

Commits:

- `change: move the main clock-skew test next to main's other clock-skew tests`:
  `test_main_continues_when_the_measurement_is_unreliable` tested `nba_trading.main`, not the client,
  and importing `nba_trading` is not allowed inside `trader.kalshi`. It moved to
  `nba_trading/tests/test_state_store.py` unchanged apart from leaving its class.
- `change: import the Kalshi number parsers directly in the reconciliation tests`: the tests used
  the module alias `kc` both for the parsers and to patch `MAX_PAGES`; after the split those live in
  different modules, so the parser tests import `_cents_from_dollars` and `_count` by name.
- `change: split KalshiClient into session, reader and trading classes`: done inside
  `kalshi/client.py` first, so the move after it is a pure relocation H3 can verify (H3 compares
  whole top-level statements, so a class split cannot happen in a `move:` commit). Every method body
  is identical; only the defining class changed.
- `move: Kalshi client into trader.kalshi, split into session, read and trade`: the move above.
- `change: point the docs at the Kalshi client's new home`: README package table,
  `architecture.md`, `design-g4-reconciliation.md`, `system-architecture.md`.
- `change: log step 2 kalshi`: this entry.

Review fix (new commits; the ones above are unchanged):

- `change: block every trader.kalshi module in the dashboard isolation tests`: the move had left
  `test_remote_app_touches_no_trading_module_even_after_login_and_pause` blocking only the parent
  `trader.kalshi`. Setting a parent to `None` in `sys.modules` does not stop an import of a
  submodule that is already cached (a full run imports `nba_trading.main` first, which caches
  `trader.kalshi.trade`), so the test had got weaker than when it named `kalshi.client`. It now
  also blocks `trader.kalshi.session`, `.convert`, `.read` and `.trade`. The three other isolation
  checks in that file (`FORBIDDEN_PREFIXES` and the two subprocess `sys.modules` scans) matched only
  the top-level name `kalshi`, so they no longer saw the moved client either; they now also reject
  `trader.kalshi` and its submodules. Passing tests stay at 1,091.
- `change: log step 2 kalshi`: this update to the entry.

Later: the pre-existing unused `except ... as e` in `get_orderbook` and `cancel_order` (pyflakes)
was moved as is. Dockerfiles needed no change (they already copy `src/` and still copy `kalshi/`
for config and preflight). CI module paths for the moved tests are a person's job after phase 1.
