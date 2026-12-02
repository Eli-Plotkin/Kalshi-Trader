# Migration log: phase 1 (structure)

Branch `restructure`, started 2026-12-02 from `main` at `4468c61`. Spec:
[`repo-structure.md`](repo-structure.md), phase 1 only: the repo matches the target layout and
passes every rule, with behavior unchanged.

Each step appends a section below: what moved where, the commits, anything not done, and any rule
that blocked correct work (rule ID, file, why). The reviewer's findings follow each step.

## Morning summary

Written 2026-12-02 for the owner reviewing `restructure`. The run did not stop: all 9 steps are done, each passed
`make check` and its review. 69 commits on `main..HEAD` (68 across the steps plus `749ac45`, which started this log).
**No rule blocked correct work in any step**, so there are no blockers to list.

`make check` on the final commit (`9b46399` plus this entry): **passed**. All 10 import-linter contracts kept,
1,176 tests passed (floor 1,091), commit check ok.

### Steps

| Step | Status | Commits | Tests after |
|---|---|---|---|
| 1 core | done | 3 (`fe3cde7`..`0a5a3ce`) | 1,091 |
| 2 kalshi | done after one review fix | 8 (`5443263`..`01c8369`) | 1,091 |
| 3 ledger | done | 11 (`6c3f361`..`de304e5`) | 1,092 |
| 4 strategies | done | 5 (`9542d4f`..`3e4523b`) | 1,093 |
| 5 engine support | done | 7 (`df52caf`..`52362aa`) | 1,112 |
| 6 engine core | done | 11 (`83518ea`..`4c4c2ea`) | 1,113 |
| 7 dashboard | done | 9 (`7916111`..`c608c7e`) | 1,142 |
| 8 discovery | done | 8 (`3a7451d`..`2bda9e6`) | 1,176 |
| 9 cleanup | done | 6 (`9cfb2ca`..`9b46399`) | 1,176 |

The one blocking review finding of the run (step 2: the dashboard isolation test blocked only the parent
`trader.kalshi`, so an already-cached `trader.kalshi.trade` could still be imported) was fixed in `905f47b`.

### Reviewer issues not fixed

All minor. Checked against the tree at `9b46399`; issues later fixed are left out (for example the stale paths in
`system-architecture.md` and `design-g4-reconciliation.md`, fixed in step 9).

- **Never built:** neither Docker image was built in any step (no Docker here). Step 9 import-checked each image's
  file set (37 bot modules, 17 dashboard modules). Build both once.
- **CI will fail:** `.github/workflows/ci.yml` (protected) still imports old module names (see "What to do next").
- **Old names in files agents may not edit or read:** `.env.example` (lines 1, 8, 12 to 14, 23, 42 to 43, and 74
  `python -m nba_trading.control resume` -> `python -m trader.engine.admin resume`), `pyproject.toml` `testpaths`,
  `Makefile` `TEST_ENV`, `scripts/gates` `LEGACY`/`ROOTS`, and the status line in `docs/repo-structure.md`.
- **Spec table vs instructions:** `docs/repo-structure.md` says the implied ask goes to core; it went to
  `trader.strategies.favorite_band` as the step 4 instructions said. Make the spec table match, or move it in phase 2.
- **`src/trader/core/fees.py`:** still float math then `math.ceil` with a -1e-9 nudge, not integer cents with explicit
  rounding (phase 2).
- **`src/trader/ledger/replication/publisher.py`:** the `Publisher` docstring says `on_alert=None` means "log only",
  but `_notify` returns silently, so stale/recovered alerts are dropped. Production passes `alerts.notify`, so only the
  wording or the behavior needs fixing.
- **`src/trader/ledger/control/__init__.py`:** `ControlPoller` now fixes the kill-switch path at construction instead
  of reading config on every poll (same in production, since the path is constant).
- **`src/trader/engine/state.py`:** jobs read settings from the module global `state.SETTINGS` instead of receiving
  them as arguments (a strict reading of D2 objects). Deferred to phase 2 run contexts.
- **Visible behavior differences, all logged:** preflight now stops on a malformed `STRATEGY_*` or control value
  (step 5); the publisher validates settings and `KALSHI_ENV` only when it starts its loop, and the admin CLI rejects an
  unknown `KALSHI_ENV` (step 6); a dashboard ledger read error now shows the `sqlite3` class name rather than pandas'
  (step 3); the dashboard no longer fails on a malformed `STRATEGY_*` value it never used (step 7); the volatility
  script fetches schedules through the shared fetcher and now gets playoff tip-off times (step 8).
- **`src/trader/dashboard/app.py`:** `SETTINGS = load_settings()` runs at script top level (that is the Streamlit
  app's startup); `remote.py` and `auth.py` read `DASHBOARD_*` directly inside functions, not through `Settings`.
- **`tests/integration/test_dashboard.py`:** imports fixtures from a module that calls `pytest.importorskip("streamlit")`,
  so without streamlit the ledger-only tests there are skipped too.
- **Docstrings describing the target, not today:** `src/trader/kalshi/__init__.py` says it converts JSON into core
  types (the client still returns dicts); `favorite_band/strategy.py` still says "the NBA price-segment bot".
- **Layout choices noted by the reviewer:** the `trader.kalshi` root plumbing is in `session.py` and `convert.py`, not
  the package `__init__`.
- **Leftover lint:** unused `except ... as e` in `src/trader/kalshi/read/__init__.py` and
  `src/trader/kalshi/trade/__init__.py` (pre-existing); unused `import pytest` in
  `favorite_band/tests/test_strategy.py`; unused `import shutil` in `src/trader/dashboard/tests/test_remote.py`;
  `trader.engine.orders._kalshi_holdings` has no callers.
- **`archive/`:** `archive/autoresearch/harness.py` and its `conftest.py` still put `misprice_discovery/` on
  `sys.path`, so that retired code no longer runs; comments in `archive/sportsbook_sourced/kalshi_feed.py:61` and its
  test still cite `nba_trading/strategy.py`.
- **Generated figures:** discovery's default figure paths now write into `src/trader/discovery/` (ignored by git and
  Docker); two untracked PNGs sit there.
- **Step 9 bookkeeping:** `tests/integration/test_dashboard.py` dropped the never-existing `nba_trading.executor` from
  its blocked list; the step 9 entry does not say that `misprice_discovery/` was already gone (removed in step 8).

### `change:` commits to read closely

The `move:` commits (`cad73d2`, `64e69ba`, `6e93074`, `17ff957`, `9fb3abc`, `7599013`, `bdc3267`, `2dd8cb3`) were
machine-checked by H3 as pure moves. These `change:` commits carry the real decisions, most important first:

1. `470382d` with `9cfb2ca`: deletes the last 5 old tests (`test_config.py`, `test_settings_parity.py`) after adding 5
   tests that pin the new loaders to the old modules' recorded values. **Needs your sign-off** under "never delete a
   test".
2. `52ffdb6`: splits the 1,450-line bot `main.py` into 9 modules plus `__main__`. The reviewer AST-compared it.
3. `52b46e2` and `83518ea`: settings loaded once at startup into `state.SETTINGS`; `require_credentials=False` for the
   publisher and admin.
4. `703df0b`: the one real logic change: the volatility script now uses the shared NBA schedule fetcher. It has not been
   run against the network; run `python -m trader.discovery.get_nba_volatility_data` once.
5. `db24254`: the dashboard's own copy of the store builders (about 40 duplicated lines, held equal by
   `tests/integration/test_store_env_parity.py`).
6. `df52caf`, `fb9496b`, `ad5f516`: the three settings loaders (engine, dashboard, discovery).
7. `055830a` and `2032d29`: alerts get settings through `configure()`; preflight reads `load_settings()` (stricter).
8. `7c62137`, `6c3f361`, `e821b61`, `41012a9`: ledger groundwork (publisher callbacks, kill-switch path argument,
   expected schema without the writer, dashboard reads as plain rows).
9. `9542d4f` and `a765301`: the missing-orderbook warning moved to the caller; sizing split out before the move.
10. `4b9411d`: `KalshiClient` split into session, reader and trading classes.
11. `fe3cde7`, `cf1bc37`, `7e442a6`: image `PYTHONPATH` and COPY lines (unbuilt).
12. `905f47b`, `4ecd473`, `1c5423b`: the dashboard isolation tests, now blocking every `trader.kalshi` and
    `trader.engine` module.
13. Deletions of dead code: `c8b981f` (NBA scoreboard functions), `3a7451d` (`get_season_schedule_map`).

### What to do next

1. **Update `.github/workflows/ci.yml`** before merging (exact lines and replacements under Step 9, "Left for a
   person"): lines 26, 73, 76, 77, 82, 106, 132 and 148 name old modules, and the `frontend-deps` and `backend-deps`
   jobs need `PYTHONPATH: src`.
2. Build both Docker images once and run the volatility script once.
3. Sign off on the replaced settings tests (step 9), or say what to restore.
4. **Decide whether to retire `docs/architecture.md`**: its paths now point at `trader.engine`, but it overlaps
   `system-architecture.md` and Part 1 describes archived code.
5. Fix the other protected files: `.env.example`, `pyproject.toml` `testpaths`, `Makefile` `TEST_ENV` and
   `PYTHONPATH`, `scripts/gates` `LEGACY`/`ROOTS` (when section H ends), and the `docs/repo-structure.md` status line
   and implied-ask row.
6. **Phase 2** (see "Not in phase 1"): integer-cents fees, explicit run contexts instead of `state.SETTINGS`, the client
   returning core types, new ledger columns and `settlement_corrections`, runs config and the multi-run engine loop,
   the positions-and-intents strategy contract, C7 type checks and admin commands.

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

### Step: 3 ledger

Moved (one `move:` commit, checked by H3; every unit relocated unchanged):

- `nba_trading/ledger.py` is split and deleted:
  - `src/trader/ledger/schema.py` (package root): `SCHEMA`, the kv keys (`KV_PEAK`,
    `KV_SCHEDULE_DATE`, `KV_ALIVE`), the migration helpers and steps, `MIGRATIONS`, `SCHEMA_VERSION`.
  - `src/trader/ledger/lock.py` (package root): `InstanceLockError`, `InstanceLock`.
  - `src/trader/ledger/write/__init__.py`: the order-outcome constants, `_now` and the `Ledger` class
    (including the reads the bot itself uses, which are `Ledger` methods).
- `src/trader/ledger/read/__init__.py`: `connect_ro` and `read_table`, the dashboard's SQL from
  `nba_trading/dashboard/data.py` (B8). `data.py` keeps the pandas side and calls `read_table`;
  `app.py` takes `connect_ro` from `trader.ledger.read`.
- `src/trader/ledger/control/__init__.py`: the pause and ack documents, bounded reads, the latch file
  and `ControlPoller` from `nba_trading/control.py`.
- `src/trader/ledger/replication/`: `snapshot.py` and `subscriber.py` whole; `store.py`
  (`Store`, `LocalDirStore`, `S3Store`, limits), `publisher.py` (`publish_once`, `Publisher`,
  `run_forever`, `status_healthy`) and `restore.py` (`restore`, `RestoreError`) without their
  environment glue.
- Importers: `main.py`, `portfolio.py`, the dashboard (`app.py`, `data.py`, `remote.py`) and every
  test that used `Ledger` or the replication modules.
- Tests now in `src/trader/ledger/tests/`: `test_ledger_migration.py`, `test_order_lifecycle.py`,
  `test_replication_snapshot.py` and `test_replication_subscriber.py` whole, and the ledger-only parts of
  `test_ledger.py`, `test_state_store.py`, `test_control.py`, `test_control_latch.py`,
  `test_replication_store.py`, `test_replication_publisher.py`, `test_replication_restore.py` and
  `test_replication_hardening.py`. Passing tests: 1,092 (1,091 plus one new test, below).

Kept in `nba_trading` (glue that reads the environment or the bot's config, rule D1; steps 6 and 7
move it into the apps):

- `nba_trading/control.py`: the admin CLI (`python -m nba_trading.control status|pause|resume`),
  `store_configured`, `build_store`.
- `nba_trading/replication/store.py`: `store_from_env`, `control_store_from_env`, `any_env_set`.
- `nba_trading/replication/publisher.py`: the CLI (`main`, `_env_float`) and `read_beacon`.
- `nba_trading/replication/restore.py`: the CLI (`main`).
- The module names stay, so every operator command, the compose `replicator` service and the docs'
  runbooks work unchanged.
- Tests that drive `nba_trading.main`, `config` or one of these command lines stay in
  `nba_trading/tests` and import the moved helpers and fixtures (`FakeStore`, `_poller`, `env`, `world`,
  `db`, `led`) from `trader.ledger.tests`.

Design choices:

- The package root holds what both sides need: `schema` (also used by the subscriber for the newest
  schema version and by the snapshot check for the expected tables) and `lock` (used by the bot and by
  restore). `read` and `replication` never import `write` (A10 holds through import-linter).
- `read` has only the dashboard's queries for now. The bot's own reads stay `Ledger` methods; splitting
  them out would change the class, which is not phase 1 work.
- `read_table` returns `(columns, rows)`, not a DataFrame: the ledger may not import pandas (B4).
- `ControlPoller` and `write_latch_file` take the kill-switch path; `Publisher` takes `on_alert` and
  `read_alive` callbacks (A5). Without callbacks a `Publisher` only logs and reads liveness from the
  ledger's kv row; the CLI passes `alerts.notify` and `read_beacon`, so the running replicator behaves as
  before.
- `control_store_from_env` moved next to `store_from_env` (both turn variables into a store). That
  let the dashboard keep one fake per real module: its test fixture now registers the control fake as
  `trader.ledger.control` and the subscriber fake as `trader.ledger.replication.subscriber`.

`change:` commits, and why:

- `change: pass the kill-switch path into the remote-pause poller and latch file`: the control code read
  `config.KILL_SWITCH_FILE`; the ledger may not import config. Poller tests that do not involve main
  use a tmp `kill_switch` fixture instead of the patched config.
- `change: give the replication publisher alert and liveness callbacks`: A5 (it imported
  `nba_trading.alerts` and `nba_trading.liveness`). Tests pass a recording callback instead of patching
  `alerts.notify`; the beacon tests pass `read_beacon`; a new test checks that the CLI wires both
  callbacks (this is the extra passing test).
- `change: derive the replica's expected schema without the writing Ledger`: `snapshot.expected_schema`
  built a throwaway `Ledger(":memory:")`, which would make replication import `write` (A10). It now runs
  `SCHEMA` and the migration steps on an in-memory database: the same result, checked.
- `change: build the control store next to the replication store`: see design choices.
- `change: read ledger tables as plain rows in the dashboard data layer`: splits the SQL from
  `pd.read_sql_query` so it can move. Frames are identical (values, dtypes, index and column types,
  checked on seeded, empty and sparse ledgers). One visible difference: a read error reaches `app.py` as
  the sqlite3 error itself rather than pandas' `DatabaseError` wrapper; the app already catches
  `sqlite3.Error`, so only the class name in the "could not be read yet" banner can differ.
- `change: reference the soon-moved ledger, control and read names directly`: code and tests that stay
  in `nba_trading` used moved names through a module alias that stays (`control.ControlPoller`,
  `data.connect_ro`), which a pure move cannot rewrite; they now import the names. The pure `Ledger`
  tests got a `led` fixture without the `main.LEDGER` patch. The subscriber's subprocess import check
  also rejects `trader.kalshi`, and the dashboard's real-modules subprocess test gets `src/` on its path.
- `change: give two subprocess tests an import path that does not depend on their location` and
  `change: find the repo root without sys.path in the subscriber import check`: the subscriber check
  found the repo root by counting directories up from its own file, which breaks when it moves; the
  first fix used `sys.path`, which E1 forbids under `src/`, so the second walks up to the repo root
  instead. The dashboard's credential-isolation run of the app also gets `src/` on PYTHONPATH, as the
  frontend image has.
- `change: point the docs at the ledger's new home`: README package table, `design-replication.md`,
  `design-g4-reconciliation.md`, `system-architecture.md`, `frontend-deployment.md`.
- `change: log step 3 ledger`: this entry.

Later:

- CI (protected) imports `nba_trading.replication.subscriber` in its frontend import check; that module
  is now `trader.ledger.replication.subscriber`. A person must update `.github/workflows/ci.yml`.
- The glue imports two private helpers from `trader.ledger.control` (`_now_iso`, `_one_line`) for the
  CLI output, and the publisher CLI logs through the moved module's `logger`, so its log lines are now
  named `trader.ledger.replication.publisher`. Both go away when the glue moves into the apps.
- `nba_trading/control.py` still turns the pause into the bot's kill switch through `config`; the engine
  step should own the kill-switch path and pass it in, as `main.py` does now.
- Images were not built (no Docker here). Both already copy `src/`, so no Dockerfile change was needed.
- `src/trader/ledger/tests/test_replication_hardening.py` keeps a few unused imports it had before the
  move (pyflakes); left as they were.

### Step: 4 strategies

Moved (one `move:` commit, checked by H3; every function relocated unchanged):

- `nba_trading/strategy.py` -> `src/trader/strategies/favorite_band/strategy.py`: `get_implied_ask`,
  `identify_favorite`, `should_buy`, `compute_limit_price`. `favorite_band/__init__.py` is empty.
- `compute_shares_to_buy` and `cap_shares` -> `src/trader/engine/sizing.py` (with `import math`).
- Tests: `TestGetImpliedAsk`, `TestIdentifyFavorite`, `TestShouldBuy`, `TestComputeLimitPrice` ->
  `src/trader/strategies/favorite_band/tests/test_strategy.py`; `TestComputeSharesToBuy` and the four
  `cap_shares` tests -> `src/trader/engine/tests/test_sizing.py` (both `tests/` with `__init__.py`).
- Importer: `nba_trading/main.py` now does `from trader.strategies.favorite_band import strategy` and
  `from trader.engine import sizing`, so its call sites and `test_retry.py`'s
  `monkeypatch.setattr(main.strategy, "compute_limit_price", ...)` are unchanged. There were no other
  importers. Passing tests: 1,093 (1,092 plus one new test, below).

Design choices:

- The module is `favorite_band/strategy.py`, not the package `__init__.py`, matching the gate
  self-test's example path and leaving `__init__.py` free for the phase 2 `Params`/`evaluate()`.
- `get_implied_ask` went to `favorite_band` as this step's instructions said. The spec's migration
  table says "implied ask to `core`"; today only the strategy uses it (core's admission test needs
  two users). Phase 2 or the discovery step can move it to `core` once a second package needs it.
- The functions keep their signatures; the snapshot/intents contract is phase 2.

`change:` commits, and why (the order differs from the instructions; see the first item):

- `change: log the missing-orderbook warning in the caller, not in identify_favorite`: made *before*
  the move, not after as instructed. With `import logging` still in its module, the move commit would
  have failed B2 (`logging` is not an allowed import in `strategies`) and C5, and every commit must
  pass `make check`. `_pre_game_body` now emits the same `logging.warning` (root logger, same text)
  when `identify_favorite` returns `None`, which happens only when neither book has an ask. A new test,
  `nba_trading/tests/test_retry.py::test_missing_orderbooks_log_the_no_orderbook_warning`, pins the
  message, level and logger; it passes on the code before and after the change.
- `change: split the sizing functions out of nba_trading.strategy into nba_trading.sizing`: main.py
  called them as `strategy.compute_shares_to_buy`/`strategy.cap_shares`; renaming those call sites to
  `sizing.*` is not a module-path change, so H3 would reject it inside the move. Split in place first
  (functions and tests unchanged, tests into `nba_trading/tests/test_sizing.py`), so the move only
  changed import lines.
- `change: point the docs at the strategy and sizing modules' new homes`: README package table rows for
  `src/trader/strategies/` and `src/trader/engine/`; `system-architecture.md` component table and diagram.
- `change: log step 4 strategies`: this entry.

Later:

- `kalshi/preflight.py` has the message "strategy.get_implied_ask expects no_dollars"; still true by
  name, left as is (preflight moves in step 5).
- The spec's migration table (protected) still lists `nba_trading/strategy.py` under "Today"; it
  describes the plan, so nothing to do.
- The strategy test file keeps its pre-existing unused `import pytest` (pyflakes).
- Images not built; both already copy `src/`, so no Dockerfile change was needed.

### Step: 5 engine support

New: `src/trader/engine/settings.py`. A frozen dataclass `Settings` and `load_settings(environ=None)`.
With no argument it calls `load_dotenv()` and reads `os.environ`, at call time only (D1, D2); a mapping
can be passed instead (tests). It covers everything the three old config modules read:

- `kalshi/config.py`: `KALSHI_ENV` (lower-cased; not prod/demo raises `ValueError`), `BASE_URL`,
  `API_KEY_ID`, `PRIVATE_KEY_PATH` (missing or empty raises the same `ValueError` text). `BASE_URLS` is a
  module constant.
- `strategy_config.py`: the `STRATEGY_*` variables, strict as before (empty means default, garbage
  raises), under the names `nba_trading/config.py` re-exported them as (`FAVORITE_PRICE_MIN`,
  `LIMIT_PRICE_BUFFER_CENTS`, ...).
- `nba_trading/config.py`: file paths, alert settings, remote-pause timing (lenient where the old code
  was: `ALERT_COOLDOWN_MINUTES`, `CONTROL_FIRST_READ_TIMEOUT_SECONDS`; strict for `CONTROL_POLL_SECONDS`
  and `CONTROL_ALERT_AFTER_SECONDS`), and the fixed scheduler/retry/skew/liveness constants as fields
  with defaults (not read from the environment), so the engine has one settings object.
- `KILL_SWITCH_FILE` still defaults to `<repo root>/STOP_TRADING`; the root is now found from
  `src/trader/engine/` (three levels up), the same directory locally and in the image (`/app`).

Not wired into the bot yet (main.py moves in step 6); `nba_trading/config.py`, `strategy_config.py` and
`kalshi/config.py` are unchanged and still used by main, the dashboard, control and discovery.

Moved (one `move:` commit, checked by H3):

- `nba_trading/{alerts,liveness,portfolio,nba_scheduler}.py` and `kalshi/preflight.py` ->
  `src/trader/engine/`. None reads the environment: alerts gets its settings through `configure()`,
  preflight's `main()` calls `load_settings()` at startup, the rest never read settings.
- Tests -> `src/trader/engine/tests/`: `test_alerts.py`, `test_portfolio.py`, `test_nba_scheduler.py`,
  `test_preflight.py` whole; the two pure tests of `test_liveness.py` (round trip, tolerant read). The
  three liveness tests that use the publisher CLI's `read_beacon` stay in `nba_trading/tests/test_liveness.py`.
- Importers: `nba_trading/main.py`, `nba_trading/replication/publisher.py`, `nba_trading/tests/` (conftest,
  concurrency, control_latch, main, state_store, wiring, replication_publisher, liveness) and the
  dashboard isolation test's blocked-module list (`kalshi.preflight` -> `trader.engine.preflight`).
- `kalshi/tests/` was left with only an empty `__init__.py` and is removed. `kalshi/` now holds only
  `config.py`.
- Passing tests: 1,112 (1,093 plus 19 new, below).

Design choices:

- Attribute names are the old module attributes, upper case, so step 6 can swap `config.X` for
  `settings.X` at each use, and alerts can read the old `config` module and the new `Settings` alike.
- One flat object rather than nested sections: what the engine reads today is one module's worth of
  names. Pieces are passed down by value or by the object.
- Alerts keep a module-level settings reference set by `configure(settings)` and read at each call,
  rather than becoming a class: callers keep `alerts.notify(level, kind, message)` (the publisher's
  `on_alert` callback signature), and tests that patch `config` attributes still see the change. Until
  configured, every alert function is a silent no-op, as with nothing configured before.
- `nba_trading/main.py` calls `alerts.configure(config)` at import, right after its imports, so every path
  that sent alerts before (including tests that call `main._event` without `run_bot`) still does. The
  publisher CLI configures alerts in `main()`, just before its loop, the only place it uses them.

`change:` commits, and why:

- `change: add trader.engine.settings, one typed settings object loaded on demand`: the loader, 12 engine
  tests (defaults, every variable, validation, leniency, immutability, `.env` loaded only with no
  argument), and `nba_trading/tests/test_settings_parity.py` (2 tests): the new loader on the test
  process's environment equals every old `config`/`kalshi.config` attribute in value and type, and every
  public old setting has a field. It lives on the old side because engine tests may not import old code;
  it goes when the old config modules do.
- `change: give alerts its settings through configure() instead of importing config`: the engine may not
  import `nba_trading.config`. `test_alerts.py` now hands alerts its own `SimpleNamespace` (the test bodies
  only changed `config` to `settings`); new tests: `configure()` is used by later calls, no settings at all
  is a no-op, main wires `config`, the publisher CLI wires `config`.
- `change: read preflight's Kalshi credentials through trader.engine.settings`: preflight imported
  `kalshi.config`. Same variables, defaults and errors. One visible difference: `load_settings()` also
  validates the strategy and bot settings, so a malformed `STRATEGY_*` number now stops preflight too
  (D2 asks for all settings validated at startup). New test pins the wiring (client built from the
  settings, env printed).
- `change: delete the unused NBA scoreboard functions from the scheduler`: `get_tip_off_time`,
  `get_todays_schedule_map`, `NBA_SCOREBOARD_URL` and the `requests` import only they used. No callers, no
  tests. (`misprice_discovery/helpers.py` has its own, different `NBA_SCOREBOARD_URL`; untouched.)
- `change: point the docs at the engine modules' new homes`: README (package table, preflight command),
  `architecture.md`, `deployment.md` (preflight commands), `design-replication.md`, `system-architecture.md`
  (diagram nodes, preflight row, G19 marked fixed).
- `change: log step 5 engine support`: this entry.

Later:

- Step 6: build `Settings` once in the bot's startup and pass it down; replace `config.X` with it in main,
  call `alerts.configure(settings)` there instead of at import, and drop `nba_trading/config.py`,
  `strategy_config.py` (for the bot) and `kalshi/config.py` with `test_settings_parity.py`. Tests that patch
  `config` attributes will need `dataclasses.replace` or a settings fixture. The Makefile's fake
  credentials (`TEST_ENV`) can go once nothing reads credentials at import (a person edits the Makefile).
- `misprice_discovery/` still imports `strategy_config` (discovery, step 8, needs its own settings).
- `nba_trading/control.py` and the dashboard still read `nba_trading.config` (steps 6 and 7).
- Operators: the preflight command is now `python -m trader.engine.preflight` (docs updated); in the bot
  image it needs `PYTHONPATH=/app/src:/app`, which the Dockerfile already sets. Images not built.
- CI (protected) does not name `kalshi/tests` or the moved modules; its image import check
  (`import nba_trading.main, nba_trading.replication.publisher, ...`) still works, since those import the
  engine modules through `src/`. Nothing new for the person updating CI after phase 1.
- Committing with `git commit -a` fails here: the gate self-tests run git while the hook's temporary
  index (`GIT_INDEX_FILE`) is set and leave a stray entry. Stage with `git add` and commit without `-a`.

### Step: 6 engine core

Moved (one `move:` commit, checked by H3; `nba_trading/replication/` and `nba_trading/main.py` are gone):

- The bot, split by job in a `change:` commit first (below), then moved with the same module names:
  `nba_trading/{state,records,killswitch,orders,cycle,settlement,health,planner,runner}.py` ->
  `src/trader/engine/`, and `nba_trading/main.py` -> `src/trader/engine/__main__.py`. The bot runs as
  `python -m trader.engine [--live]`.
  - `state`: what the running bot shares between jobs: `SETTINGS`, `LEDGER`, `SCHEDULER`, `CONTROL_POLLER`,
    `CONTROL_BUILD_FAILED`, `DRY_RUN`, `TRADE_LOCK`.
  - `records`: ledger writes: `event` (also the alert), `decision`, `equity_snapshot`, the saved schedule.
  - `killswitch`: `kill_switch_source`/`kill_switch_active` and the control poller's start, first read, stop.
  - `orders`: fill check, position sync and adoption, `resolve_order`/`resolve_pending`, startup
    `recover_orders`, the legacy ambiguous-order fallback.
  - `cycle`: one decision pass per game: `pre_game_job`, `_pre_game_body` (including the order itself), retries.
  - `settlement`: `sync_fills`, `settle_open_orders`, `settle_paper_trades`.
  - `health`: the 30-minute health job and its registration.
  - `planner`: `setup_daily_schedule` and its job registration.
  - `runner`: logging, liveness job, live confirmation, clock skew, `run_bot`, `_run_locked`, `_run_loop`, and
    `main(argv)` (the command line, formerly the `__main__` block).
- Replication and control glue: `nba_trading/replication/store.py` -> `src/trader/engine/replicate.py`
  (`store_from_env`, `control_store_from_env`, `any_env_set`, plus `store_configured`/`build_store`, moved there
  from the control CLI first); `replication/publisher.py` -> `engine/publish.py`; `replication/restore.py` ->
  `engine/restore.py`; `nba_trading/control.py` -> `engine/admin.py` (the spec's `engine.admin`). Commands:
  `python -m trader.engine.admin status|pause|resume`, `python -m trader.engine.publish`,
  `python -m trader.engine.restore`. The publisher still gets `alerts.notify` and `read_beacon` as its callbacks.
- Tests -> `src/trader/engine/tests/`: `test_main` -> `test_cycle`, `test_ledger` -> `test_ledger_wiring`,
  `test_control` -> `test_remote_pause`, `test_control_latch` -> `test_remote_pause_latch`,
  `test_replication_publisher` -> `test_publish`, `test_replication_restore` -> `test_restore`,
  `test_replication_store` and `test_replication_hardening` -> `test_replicate`, the three beacon tests join
  `test_liveness`; `conftest`, `fakes`, `test_wiring`, `test_concurrency`, `test_retry`, `test_review_fixes`,
  `test_g4_reconciliation`, `test_state_store` keep their names. `test_wiring`'s check of
  `nba_trading.config._float_env` stays with that module in `nba_trading/tests/test_config.py`.
- Module paths in strings moved with them: the `Dockerfile` CMD, `deploy/entrypoint-bot.sh`, the compose
  replicator command, the dashboard's lazy store imports and resume hint, the ledger's "python -m ... resume"
  messages, and the dashboard isolation tests.
- Passing tests: 1,113 (1,112 plus one new settings test, below). No test was skipped or removed.

Settings: `runner.main()` calls `load_settings()` once and passes the object to `run_bot(dry_run, settings)`,
which keeps it in `state.SETTINGS` for the jobs and calls `alerts.configure(settings)` (no longer at import).
Every `config.X` is now `state.SETTINGS.X`. `admin` and `publish` load with
`load_settings(require_credentials=False)`.

Design choices:

- Shared run state lives in one module (`state`), read as `state.X`, rather than being passed to every job as
  an argument. The jobs already took `client, portfolio, high_water, scheduler, game, dry_run`; threading the
  settings and ledger through every APScheduler job signature as well would have changed every call and test
  for no behaviour gain. The settings are still read once, at startup, by the runner (D2), and nothing reads
  them at import. Passing a run context explicitly fits phase 2's multi-run loop, which needs one per run.
- Helpers called across modules lost their leading underscore (`_event` -> `records.event`, `_decide` ->
  `records.decision`, `_snapshot` -> `records.equity_snapshot`, `_TRADE_LOCK` -> `state.TRADE_LOCK`,
  `_sync_positions`, `_resolve_order`, `_resolve_pending`, `_schedule_fill_check`, `_reconcile_ambiguous_order`,
  `_parse_utc`, `_kill_switch_source`, the three control-poller functions, `_register_health_job`). Every
  cross-module call is module-qualified, so a test that patches `records.mark_game_fired` (say) still reaches
  the caller in `cycle`.
- `planner`, not `schedule`, so the module does not clash with the many local variables called `schedule`.
- `replicate` holds only environment-to-store glue (no alerts import), because the old dashboard imports it
  and the frontend image has no `requests`; the command lines are separate modules.
- The admin and publisher command lines do not need Kalshi credentials, so `load_settings` gained
  `require_credentials=False` (the replicator container has none).

`change:` commits, and why:

- `change: let the tools that never trade load settings without Kalshi credentials`: `require_credentials`
  flag, plus a test (the extra passing test). Missing credentials stay empty instead of raising; a bad
  `KALSHI_ENV` still raises.
- `change: load the bot's settings once at startup and read them from trader.engine.settings`: main.py stopped
  importing `nba_trading.config` and `kalshi.config`. The admin command line passes the kill-switch path to each
  subcommand; the publisher configures alerts from `load_settings(require_credentials=False)`. Tests: an autouse
  fixture gives every test the default settings (fake credentials, lookup delay 0 as before); config patches
  became `use_settings()`/`use_kill_switch()` (the admin command line reads `KILL_SWITCH_FILE` from the
  environment, so that helper sets both); the two "alerts get the config" tests now check that `run_bot` and the
  publisher hand alerts their settings; `run_bot` is called with the test's settings. Visible differences: the
  admin command line now also rejects an unknown `KALSHI_ENV` (it validated the strategy numbers before too, via
  `nba_trading.config`). The publisher used to validate those variables at import, in every mode; it now
  reads them only when it starts its loop (not for `--once` or `--healthcheck`), and also rejects an unknown
  `KALSHI_ENV` there.
- `change: build the control store next to the other stores built from the environment`: `store_configured`
  and `build_store` from the control CLI into `nba_trading/replication/store.py`, so the bot did not depend on
  the CLI module and the move could put all store glue in `replicate`. Tests patch `replicate.build_store`.
- `change: split the bot's main.py by job, with the shared state in one module`: see the module list above.
  Checked by undoing the qualification and renames and comparing every statement with the old file: only
  docstrings, the "state.LEDGER is None" error text and the entry point (`__main__` block -> `runner.main`)
  differ. Tests patch and call the module that owns each name. `test_review_fixes`' tolerant
  `getattr(main, name, set()).clear()` of the "already reported" sets now names `orders`/`settlement`; left on
  `main`, it would silently have stopped clearing them.
- `change: keep the bot tests' beacon in tmp through the ledger path, not by patching alive_path`: the old
  autouse patch of `liveness.alive_path` would, once in `trader/engine/tests`, also have replaced the function
  `test_liveness.py` there checks. The default test settings now put `LEDGER_FILE` in tmp, so the beacon lands
  there through the real function.
- `change: fake only the store module in the remote dashboard tests, not its package`: the fixture also faked
  the `nba_trading.replication` package; a module registered under its full name is enough (checked: without the
  fake, 15 tests fail). Lets the move rename the faked module without restructuring the fixture.
- `change: call the pause command line through an 'admin' alias in its tests`: so the move changed only imports.
- `change: keep every bot module out of the dashboard in its isolation tests`: the move mapped the old
  `nba_trading.main` there to `trader.engine.runner`; the bot is now several modules, so the source scan, both
  subprocess `sys.modules` scans and the blocked-imports run now name all of them (step 2's lesson). The
  dashboard may still import `trader.engine.replicate`.
- `change: point the docs at the bot's new home in trader.engine`: README, `architecture.md`, `deployment.md`,
  `frontend-deployment.md`, `design-replication.md`, `design-g4-reconciliation.md`, `system-architecture.md`, and
  docstrings that named `main.py`; preflight's positions message names `orders._kalshi_positions`.
- `change: log step 6 engine core`: this entry.

Not deleted, because something still uses them:

- `nba_trading/config.py` and `strategy_config.py`: the dashboard reads `config` (ledger path, kill switch,
  drawdown and exposure limits), and `config` imports `strategy_config`; `misprice_discovery/` imports
  `strategy_config` too. Steps 7 and 8.
- `kalshi/config.py`: nothing runs it, but `nba_trading/tests/test_settings_parity.py` compares the new loader
  with it. Deleting it would mean cutting that comparison, i.e. weakening a test; it goes with the parity test
  when `nba_trading/config.py` goes (step 7). Until then the Makefile's fake credentials stay needed.

Later:

- CI (protected) still names the old modules: the backend import check
  (`import nba_trading.main, nba_trading.replication.publisher, nba_trading.replication.restore,
  nba_trading.control`) and the image check fail now; the frontend check imports `nba_trading.control` and
  `nba_trading.replication.subscriber`. New names: `trader.engine` (`runner`, `publish`, `restore`, `admin`,
  `replicate`). A person updates `.github/workflows/ci.yml`.
- Step 7: the dashboard (old code) now imports `trader.engine.replicate` for `store_from_env` and
  `control_store_from_env`. Once it is `trader.dashboard`, A1 forbids that: give it its own environment glue,
  or move the two builders into `trader.ledger.replication.store` with the environment passed in (no
  `os.environ` default, D1). Also delete `kalshi/config.py` and the parity test with `nba_trading/config.py`.
- Operators: the commands changed (`python -m trader.engine`, `trader.engine.admin`, `.publish`, `.restore`);
  compose, the entrypoint, the Dockerfile CMD and the docs follow. The backend image still copies `kalshi/`,
  `nba_trading/` and `strategy_config.py`, which the bot no longer needs; harmless, left for a later cleanup.
  Images not built (no Docker here).
- Moved as is: `orders._kalshi_holdings` has no caller; some continuation lines in the split modules are no
  longer aligned after qualification; `test_settings_parity.py`'s comment about conftest patching the lookup
  delay on the old module is now stale (it no longer does; the comparison still passes).

### Step: 7 dashboard

Moved (one `move:` commit, checked by H3; `nba_trading/dashboard/` is gone):

- `nba_trading/dashboard/{app,auth,data,freshness,remote}.py` -> `src/trader/dashboard/`. Run with
  `streamlit run src/trader/dashboard/app.py` and `src` on `PYTHONPATH` (the Makefile and the frontend image
  set it). The frontend image's CMD follows.
- Tests:
  - `src/trader/dashboard/tests/`: `test_freshness.py` whole; `test_data.py` (the four `test_dashboard.py` tests
    that need no seeded ledger); `test_remote.py` (from `test_dashboard_remote.py`: the fixtures and helpers, the
    unit tests of `auth` and `remote`, the source scan, the subprocess run of the app without Kalshi credentials,
    the packaging and docs checks, the login-budget tests).
  - `tests/integration/test_dashboard.py`: every test that seeds a ledger with `trader.ledger.write.Ledger` (most of
    both files: they render the app over a written ledger) or uses engine modules (the real-modules import check
    and the end-to-end publisher -> bucket -> subscriber -> dashboard test). It imports the remote fixtures (`env`,
    `fake_clock`) and helpers from `trader.dashboard.tests.test_remote`.
- Passing tests: 1,142 (1,113 plus 29 new, below). No test was skipped or removed.

Why so many dashboard tests are integration tests: A7 forbids `trader.ledger.write` in `trader.dashboard`, tests
included (import-linter checks `trader.dashboard.tests` too). Seeding through raw SQL instead would have rewritten
the fixtures; seeding through the real writer is part of what they check, so they moved whole to
`tests/integration/` (F2).

Design choices:

- `trader.dashboard.settings`: a frozen `Settings` (`LEDGER_FILE`, `KILL_SWITCH_FILE`, `MAX_DRAWDOWN_PCT`,
  `MAX_EXPOSURE_PCT`, the only `config` values the app used) and `load_settings(environ=None)`, the engine's
  pattern. The app calls it once at the top of each Streamlit run (a run is the app's startup; D2). Same
  variables, defaults (the kill switch at the repo root, three levels above `src/trader/dashboard/`) and
  strictness as `config`/`strategy_config`.
- `trader.dashboard.stores`: the dashboard's own copy of `store_from_env` and `control_store_from_env` (the
  REPLICATION_*/CONTROL_* glue). A1 forbids importing `trader.engine.replicate`. Moving the builders into
  `trader.ledger` with the environment passed in was the other option (step 6's note), but it would have put the
  variable names inside the ledger, which D1 keeps out. The cost is about 40 duplicated lines, so an integration
  test (`tests/integration/test_store_env_parity.py`) checks that both copies give the same store in every
  configuration case. `remote.py` still imports it lazily, so it imports without boto3.
- The DASHBOARD_* variables stay read by `remote` and `auth` inside their functions, as before; folding them into
  `Settings` would change those modules' interfaces and tests, so it is left for later.
- `settings.py` and `stores.py` were created in `src/trader/dashboard/` before the move (old code may import new
  code), so their repo-root and import paths never had to change in a `move:` commit.

`change:` commits, and why:

- `change: let the dashboard catch ledger read errors as trader.ledger.read.ReadError`: the app imported `sqlite3`
  only for `except sqlite3.Error` (B8). `ReadError` is that same class, so nothing changes. New
  `src/trader/ledger/tests/test_read.py` (2 tests).
- `change: give the dashboard its own settings loader instead of nba_trading.config`: A7 and D2. The kill-switch
  tests set `KILL_SWITCH_FILE` in the environment instead of patching `config`. New: 7 tests of the loader and a
  parity test in `nba_trading/tests/test_settings_parity.py` (the loader equals `config` on the test environment).
  Visible difference: the dashboard no longer imports `config`, so a malformed `STRATEGY_PRICE_MIN`,
  `_PRICE_MAX`, `_BANKROLL_FRACTION` or `_LIMIT_BUFFER_CENTS` no longer stops it (it never used them); the two
  limits it shows are still strict.
- `change: build the dashboard's stores from the environment in trader.dashboard.stores`: see design choices. The
  remote tests fake `trader.dashboard.stores` where they faked `trader.engine.replicate`. New: 10 tests of the
  copy, 9 parity cases.
- `change: keep every engine module out of the dashboard in its isolation tests`: now that the dashboard needs no
  engine module, the source scan and the subprocess `sys.modules` scan reject any `trader.engine` module, and the
  blocked-imports run blocks all of them (`ENGINE_MODULES`), not only the bot's.
- `change: drop the dashboard's sys.path edit and find its files without fixed paths in the tests`: E1 (the
  `sys.path.insert` in `app.py`; also a `skipif` in the end-to-end test that called `__import__` to see whether
  the control modules existed yet, always false now, so the test already always ran). The tests find `app.py`,
  `auth.py` and `remote.py` from the imported modules and the repo root by walking up to `pyproject.toml`, so the
  move did not have to change those expressions.
- `change: the frontend image copies only src/ now that the dashboard is trader.dashboard`: `Dockerfile.frontend`
  drops `nba_trading/` and `strategy_config.py`, `PYTHONPATH=/app/src`. The subprocess credential-isolation run
  now has only `src/` on its path, like the image, so it also proves the app needs no old package. The packaging
  test checks that every `COPY` source exists rather than naming the old ones.
- `change: point the docs at the dashboard's new home in trader.dashboard`: README (package table, run command),
  `architecture.md`, `frontend-deployment.md`, `system-architecture.md`, `design-replication.md`.
- `change: log step 7 dashboard`: this entry.

Not deleted, because tests still use them (deleting would mean deleting tests):

- `nba_trading/config.py` (used by nothing but `nba_trading/tests/test_config.py` and the parity tests),
  `kalshi/config.py` (parity test only) and `strategy_config.py` (also `misprice_discovery/`). Removing them means
  removing `test_config.py` and `test_settings_parity.py` (4 tests), which a person should decide; `nba_trading/`
  is otherwise empty. The Makefile's fake credentials can go with `kalshi/config.py`.

Later:

- CI (protected) still imports `nba_trading.dashboard.*`, `nba_trading.control` and
  `nba_trading.replication.subscriber` in the frontend import check and the frontend image check. New names:
  `trader.dashboard.{data,freshness,auth,remote,settings,stores}`, `trader.ledger.control`,
  `trader.ledger.replication.subscriber`. A person updates `.github/workflows/ci.yml`.
- Streamlit Community Cloud (an optional route in `frontend-deployment.md`) needs `src` on `PYTHONPATH`; the old
  `sys.path` insert only added the repo root, so this route has needed it since step 3. The doc now says so.
- The frontend image still copies all of `src/` (engine and Kalshi client code included, though never imported);
  it could copy only `trader/{core,ledger,dashboard}`. Images not built (no Docker here).
- Unused imports kept from before the move: `shutil` in `test_remote.py` (pyflakes).
- `tests/integration/test_dashboard.py` imports `trader.dashboard.tests.test_remote`, which calls
  `pytest.importorskip("streamlit")` at import: without streamlit the whole file is skipped, including the
  ledger-only data tests (before, only the remote file was). Streamlit is installed wherever the tests run.

### Step: 8 discovery

Moved (one `move:` commit, checked by H3; `misprice_discovery/` is gone):

- `misprice_discovery/{analyze_multisport,build_multisport_research_dataset,build_nba_research_dataset,
  edge_validation,friction_simulator,get_nba_volatility_data,helpers,kelly_simulator,walk_forward_validation}.py`
  -> `src/trader/discovery/`. Scripts run as `python -m trader.discovery.<script>` from the repo root.
- Tests -> `src/trader/discovery/tests/` (all six files whole, plus the new `test_settings_wiring.py`).
  Passing tests: 1,176 (1,142 plus 34 new, below). No test was skipped or removed.
- File paths: datasets are still read and written relative to the working directory
  (`kalshi_*_dataset.csv`, `kalshi_nba_volatility_data.csv`), as before. The default figure paths that
  pointed into the package folder (`misprice_discovery/<name>.png`) now point into its new folder
  (`src/trader/discovery/<name>.png`); `.gitignore` follows. `test_main_default_out_path_uses_band`
  creates and checks that relative folder under its tmp working directory, as it did the old one.
- Nothing outside the package imported it. `trader.discovery` imports only itself (A1, A8): no
  `trader.engine`, `ledger` or Kalshi client import, and no old package (checked by importing every script
  with only `src/` on the path).

New modules:

- `trader.discovery.settings`: frozen `Settings` (`PRICE_MIN`, `PRICE_MAX`, `SPORT`) and
  `load_settings(environ=None)`, the engine's and dashboard's pattern. Same variables, defaults and strictness
  as before (`STRATEGY_PRICE_MIN`/`_MAX` through `strategy_config`: unset or empty means 50/99, anything else must
  parse as an int; `STRATEGY_SPORT` through `os.getenv(..., "NBA")`).
- `trader.discovery.nba_schedule`: the one NBA schedule fetcher (below).

`change:` commits, and why:

- `change: delete the unused get_season_schedule_map from the discovery helpers`: no callers, no tests;
  `NBA_SCOREBOARD_URL` and the `requests` import were used only by it.
- `change: give discovery its own settings, read when each script parses its command line`: the five
  analysis scripts read the band from `strategy_config` and the sport from `os.getenv` at import (D2; and new
  code may not import `strategy_config`). Each `_parse_args` now calls `load_settings()` once and uses it for the
  `--low`/`--high`/`--sport` defaults; the module constants `DEFAULT_LOW`, `DEFAULT_HIGH`, `DEFAULT_SPORT` and
  analyze_multisport's unused `OUT_PNG` are gone (no test or other module used them).
  `analyze_multisport.PRICE_LOW/PRICE_HIGH` (the band in its chart titles) start as `None`; `main()` sets them
  before plotting, as it always did. New: 7 tests of the loader, a parity test against `strategy_config` in
  `nba_trading/tests/test_settings_parity.py`, and 18 tests that every script takes its defaults from the
  settings when it parses, flags still win, and a bad band stops it. Visible difference: a malformed
  `STRATEGY_PRICE_MIN`/`_MAX` now fails when a script starts rather than when it is imported.
- `change: import the discovery modules by package name and drop the tests' sys.path edit`: the modules
  imported each other by bare name (`from helpers import ...`), which only worked from inside the folder or
  with `misprice_discovery/tests/conftest.py` putting the folder on `sys.path` (E1). They now import
  `misprice_discovery.<module>`, so the move only had to rename module paths; conftest held nothing else and is
  deleted. The run instructions in the docstrings became `python -m ...`. (`get_nba_volatility_data` already
  used the package import, so it could only be run with `-m` before.)
- `change: fetch NBA schedules in one place, trader.discovery.nba_schedule`: the research builder's fetcher
  (current CDN file, then archive files in parallel batches until the needed seasons are found, then the
  stats.nba.com backfill that adds playoff games) moved unchanged into `nba_schedule`, with the season-string
  helpers and `infer_required_seasons`; `get_event_key` moved next to `parse_event_ticker` in `helpers`. The
  volatility script's own fetcher (`load_multiseason_schedules`: every season, sequential, its own timeouts and
  stopping rule) is deleted; it now asks for the seasons its markets span. The multisport builder imports the
  fetcher from its new home. Each script keeps its own `build_schedule_index`: they build different records
  (the builder keeps preseason games and tip-off datetimes, the volatility script drops preseason and keeps a
  timestamp), so they were not merged. `nba_schedule` has its own per-thread `requests.Session`, so the
  builder's schedule calls no longer share a session with its Kalshi calls (no visible effect). New: 8 tests
  (season helpers, seasons from tickers, the fetcher against a fake session: current file, archives, stopping
  rule, stats backfill; the volatility script asks for its markets' seasons).
  Visible difference, volatility script only: it fetches only the seasons it needs, with the builder's
  timeouts, and gains the stats.nba.com backfill, so playoff games the CDN archives lack now get a tip-off time
  and can appear in its CSV. With no NBA markets it now prints "No NBA schedule data" instead of "No new
  qualifying games"; both write nothing. No test calls the network; a person may want to run
  `python -m trader.discovery.get_nba_volatility_data` once.
- `change: keep trader.discovery and its figures out of the image build context`: both images `COPY src`,
  which would now ship the research code (neither image copied `misprice_discovery/` before) and the figures
  the scripts write next to it. `.dockerignore` leaves out `src/trader/discovery/`; the Dockerfile comment says
  so.
- `change: point the docs at the research code's new home in trader.discovery`: README package table,
  `architecture.md`, `system-architecture.md`, and the docstrings of `trader.engine.runner` and `strategy_config`.
- `change: log step 8 discovery`: this entry.

Process note: the first attempt at the move commit picked up two locally generated figures that had been
ignored as `misprice_discovery/*.png` (the same commit changed that ignore line). The pre-commit gate let it
through (H3 checks commits already on the branch, so it cannot see the one being made) and flagged it on the
next commit attempt. That commit was undone with `git reset --soft` before anything was built on it, and
remade without the figures; it was never pushed and no figure is in the branch history. The two local
figures now sit in `src/trader/discovery/`, ignored by git and by Docker.

Later:

- `.env.example` still names `misprice_discovery/` in four comments; agents cannot read that file (G4), so a
  person should change them to `trader.discovery`.
- `strategy_config.py` is now read only by `nba_trading/config.py` and the parity tests (see step 7's note on
  removing the old config modules together with `test_config.py` and `test_settings_parity.py`).
- `pyproject.toml` (protected) still lists `misprice_discovery` in `testpaths`; a missing path is ignored.
- Kept as they were: `edge_validation.kalshi_fee_cents` (numpy, fractional cents, a different quantity from
  `trader.core.fees`) and `build_nba_research_dataset.settlement_pnl_cents` (one contract, no fee, also used by
  the multisport builder); neither is the core function, so neither was renamed or rebuilt on it. The
  volatility script keeps its own `get_session`, `price_to_cents` and candle helpers, close to but not the same
  as the builder's (its `price_to_cents` parses differently); merging them would change its output and was not
  part of this step. Pre-existing pyflakes warnings (unused imports in `friction_simulator` and
  `kelly_simulator`, two f-strings without placeholders) moved as they were.
- CI (protected) does not run or import the research code; nothing new for the person updating it.

### Step: 9 cleanup

Deleted (nothing ran or imported them any more): `kalshi/` (`__init__.py`, `config.py`), `nba_trading/`
(`__init__.py`, `config.py`, `tests/__init__.py`, `tests/test_config.py`, `tests/test_settings_parity.py`) and
`strategy_config.py`. All code now lives under `src/trader/`. The root `conftest.py` stays: it is what keeps pytest
out of `archive/` (`collect_ignore`), which still holds code whose imports no longer resolve.

The two old test files, and why they were replaced rather than kept: their only subjects were the modules this step
deletes. `test_config.py` checked `nba_trading.config._float_env` (a malformed `ALERT_COOLDOWN_MINUTES` falls back to
15); `trader.engine.settings` has the same rule, covered by
`test_alert_cooldown_and_first_read_timeout_fall_back_when_malformed`. `test_settings_parity.py` (4 tests) compared
each new loader with the old modules on the test environment; its own docstring said it goes with them. To keep what
it proved, the first commit of this step recorded the old modules' values (by importing them, with dotenv disabled so
no local settings file was read) for a credentials-only environment and an every-variable environment, and added 5
tests that hold the loaders to those values in value and exact type, while the parity tests still ran beside them:
`src/trader/engine/tests/test_settings_retired_values.py` (3: defaults, every variable, the field set is exactly the
36 old public names), `src/trader/dashboard/tests/test_settings_retired_values.py` (1) and
`src/trader/discovery/tests/test_settings_retired_values.py` (1). Passing tests: 1,181 after that commit, 1,176 after
the deletion, the same as before the step. **A person should confirm this replacement is acceptable**: the working
rule says never delete a test; the step's instructions say delete the old packages, and those 5 tests were their last
users (step 7 left this decision open).

Images:

- `Dockerfile` (bot and replicator): `PYTHONPATH=/app/src`; copies only `src/trader/__init__.py` and
  `src/trader/{core,kalshi,strategies,ledger,engine}`, plus `deploy/`; no more `kalshi/`, `nba_trading/`,
  `strategy_config.py`. CMD unchanged (`python -m trader.engine`). The kill switch default is still `/app/STOP_TRADING`
  (three levels above `src/trader/engine/`); compose sets it to the volume anyway.
- `Dockerfile.frontend`: copies only `src/trader/__init__.py` and `src/trader/{core,ledger,dashboard}`, plus
  `.streamlit/`. CMD unchanged (`streamlit run src/trader/dashboard/app.py`).
- Checked without Docker: each image's file set (those packages, tests removed) copied into an empty folder, then
  every module imported with only that `src/` on the path and the repo out of reach: 37 bot modules, 17 dashboard
  modules, all import, and no old package is loaded. Images still not built (no Docker here).
- `.dockerignore`: keeps `src/trader/discovery/` out as a second guard (comment says neither Dockerfile copies it).
- `docker-compose.yml` and `deploy/` needed nothing: they already use `python -m trader.engine`,
  `trader.engine.publish` and `trader.engine.admin`, and name no old path.

`change:` commits, and why:

- `change: pin the settings loaders to the values the retired config modules gave`: see above (5 new tests).
- `change: each image copies only the src/trader packages it imports`: the image work above. The dashboard packaging
  test (`test_the_files_the_dockerfile_copies_exist_...`) asserted `"src"` was a COPY source; it now asserts
  `"src/trader/dashboard"` is. Its other checks (every source exists, no secrets, nothing that can trade) are unchanged.
- `change: delete the old packages kalshi/, nba_trading/ and strategy_config.py`: the deletion.
- `change: drop the remaining references to the deleted packages in code and comments`: the settings modules'
  docstrings and comments call the old modules retired (the provenance is kept on purpose); `dashboard/app.py`'s
  no-trading note names `trader.kalshi` and `trader.engine`; two engine test docstrings; the `python-dotenv` comment in
  `requirements-frontend.txt`. `tests/integration/test_dashboard.py` no longer blocks `nba_trading.executor` in its
  no-trading-import run: that module never existed in this repo's history (checked with `git log --all`), so blocking
  it did nothing. It still blocks top-level `kalshi`, harmless and left.
- `change: point the docs at the finished src/trader layout`: README (bot named `trader.engine`, old rows gone,
  `PYTHONPATH=src`), `architecture.md`, `frontend-deployment.md`, `design-g4-reconciliation.md`, `system-architecture.md`.
- `change: log step 9 cleanup`: this entry.

`docs/architecture.md`: its paths now name `trader.engine` and its modules (bot heading, data flow, the admin resume
command, a dead link to `sportsbook_sourced/CLAUDE.md` now points at the archive folder), and its intro no longer says
it describes the pre-migration code. Much of it overlaps `system-architecture.md` and Part 1 describes archived code.
**A person decides whether to retire it**; its intro says so. `system-architecture.md` section 8.3 keeps its dated
entries, which cite the old paths as they were when written; the evidence-tag line says so.

Left for a person (protected or unreadable to agents):

- `.github/workflows/ci.yml` still names old modules. Exactly:
  - line 26: comment `kalshi/config.py raises at import if these are missing`. Nothing reads credentials at import
    now; the `env` block (lines 25 to 30) can go, or the comment can say the values are dummies.
  - line 73: `import nba_trading.dashboard.data, nba_trading.dashboard.freshness, nba_trading.dashboard.auth,
    nba_trading.dashboard.remote, nba_trading.control, nba_trading.replication.subscriber` ->
    `trader.dashboard.data, trader.dashboard.freshness, trader.dashboard.auth, trader.dashboard.remote,
    trader.ledger.control, trader.ledger.replication.subscriber`.
  - line 76: `nba_trading.dashboard.remote, nba_trading.control, nba_trading.replication.subscriber` -> as line 73.
  - line 77: `m.split('.')[0] in ('kalshi', 'apscheduler', 'agent_trader') or m == 'nba_trading.main'` -> also reject
    `m.startswith(('trader.kalshi', 'trader.engine'))` (the bot is now several `trader.engine` modules).
  - line 82: `nba_trading/tests/test_freshness.py` -> `src/trader/dashboard/tests/test_freshness.py`.
  - line 106: `import nba_trading.main, nba_trading.replication.publisher, nba_trading.replication.restore,
    nba_trading.control` -> `trader.engine.runner, trader.engine.publish, trader.engine.restore, trader.engine.admin`.
  - line 132: `import nba_trading.main, nba_trading.replication.publisher, nba_trading.control` ->
    `trader.engine.runner, trader.engine.publish, trader.engine.admin` (the image sets `PYTHONPATH=/app/src`).
  - line 148: `nba_trading.dashboard.freshness, .auth, .remote, .data` -> `trader.dashboard.freshness, .auth, .remote,
    .data`.
  - The `frontend-deps` (lines 67 to 82) and `backend-deps` (lines 104 to 107) jobs run from the checkout with no
    `PYTHONPATH`; with the code under `src/` they need `PYTHONPATH: src` in their `env`, or the imports on lines 73,
    76 and 106 fail even with the new names.
- `Makefile`: `TEST_ENV` and its comment (lines 10 to 12) exist only because the old `kalshi/config.py` raised without
  credentials; it can go, and `PYTHONPATH := src:.` can become `src`. Checked: the full suite passes (1,176) with
  `PYTHONPATH=src` and none of `API_KEY_ID`, `PRIVATE_KEY_PATH`, `KALSHI_ENV` set.
- `pyproject.toml`: `testpaths` still lists `kalshi`, `nba_trading`, `misprice_discovery`; none exists now (ignored).
- `scripts/gates/check_rules.py` (`LEGACY`) and `check_commits.py` (`ROOTS`) still name the old packages; they guard
  the migration and go with section H when it ends.
- `docs/repo-structure.md`: its status line says the migration has not started, and it says `architecture.md`
  describes today's code. The migration table is the plan, so its old paths are fine.
- `.env.example` (agents may not read it, G4) names old paths on lines 1 (`kalshi/config.py`), 8
  (`strategy_config.py`), 12 to 14, 23 and 42 (`misprice_discovery/`, `nba_trading/`), and 74
  (`python -m nba_trading.control resume` -> `python -m trader.engine.admin resume`).
- `CLAUDE.md` (protected): names none of the old paths; nothing to do.
