# Repository structure and rules

*Status: agreed 2026-12-01. Phase 1 (structure) was done on 2026-12-02 on the `restructure`
branch: the code is in this layout and passes every rule. Phase 2 (behavior) has not started. See
[`migration-log.md`](migration-log.md).*

This repo is built so that code written by an AI agent can be trusted without line-by-line
review. The main tool is structure: each package has one job, the packages it may depend on are
written down, and deterministic checks fail any change that breaks those rules. This document is
the source of truth for the rules. The checks enforce it; when the two disagree, fix the check.

## Layout

```
pyproject.toml          project and pytest settings; `src/` is on the import path via config only
.importlinter           indirect dependency rules (section A)
Makefile                `make check` runs every gate
scripts/gates/          our own checks (sections A to E, H) and their self-test
src/trader/
    core/               pure types and math shared by two or more packages
    kalshi/             exchange client: read/ and trade/, Kalshi JSON -> core types
    strategies/         one subpackage per strategy: pure evaluate() + Params
    ledger/             schema, migrations, read/, write/, control/, replication/
    engine/             the bot: scheduling, runs, risk, sizing, orders, settlement, admin
    dashboard/          display; reads the ledger replica
    discovery/          dataset builders, validation, backtests
tests/integration/      the only tests that may span packages
archive/                retired code; importable by nothing
```

## What each package does

**core**: the shared vocabulary and arithmetic. Types passed between packages (`OrderBook`,
`Snapshot`, `Signal`, `Skip`), fee math, settlement PnL, price conversions. Admission test, all
three required: pure (no network, files, database, clock, environment or randomness); used by two
or more packages; a fact or definition, not a tunable choice. No `utils` or `common` modules.
Money is integer cents with every rounding step explicit. Types are immutable.

**kalshi**: talking to the exchange. `kalshi.read` (markets, orderbooks, fills, settlements) and
`kalshi.trade` (place and cancel orders) are separate so that only the engine can trade. Converts
Kalshi's JSON into `core` types; nothing outside this package sees raw API responses. Receives
credentials as arguments.

**strategies**: decision logic. Each strategy is a subpackage with a `Params` type and a pure
`evaluate()`. A strategy proposes; the engine disposes:

| Strategy owns | Engine owns |
|---|---|
| Which data it needs (declared, not fetched) | Fetching it |
| Whether there is an edge, which side, the worst acceptable price | Placing and cancelling orders |
| The size it wants (`size_hint`) | The size it gets |
| Its parameter schema | Paper or live, on or off, budgets, loss limits |

The contract is designed for strategies that also exit and trade during a game, even though the
first one only enters before tip-off: `evaluate(snapshot, positions, params)` returns a list of
intents (buy, sell, cancel), possibly empty, with a reason. `now` arrives in the snapshot, so a
backtest replays the exact live code.

**ledger**: the bot's record of what it did and what happened. Owns the schema and all SQL.

- The chain: decision -> order -> fill -> settlement, each pointing to the one before.
- Facts are append-only. A correction is a new row (`settlement_corrections`), never an edit.
- Totals (positions, PnL, budget used) are computed from facts; any cache must be rebuildable.
- Every decision stores its run name, strategy version, params and input snapshot, so any past
  decision can be replayed through current code.
- Paper and live runs use the same chain; paper fills are simulated.
- Schema changes are numbered migrations, each tested against an old database.
- Scheduling state is the engine's working memory and is kept apart from the trading record.
- Kalshi is the authority on money; reconciliation checks the ledger against it.

`ledger.read` is for everyone allowed to see the ledger; `ledger.write` only for the engine.
Pieces both sides need (the schema, its version, migrations, the instance lock) live in the
`ledger` package root, so `ledger.read` and `ledger.replication` never need `ledger.write`. The
dashboard's queries live in `ledger.read`; no other package talks to the database (B8).
`ledger.control` is the command channel between dashboard and engine: an account-wide pause and
per-run pauses, each acknowledged by the engine.

**engine**: the bot. Reads the runs config, schedules cycles, builds snapshots, calls each enabled
run's strategy, applies sizing and risk limits, places orders, settles, reconciles, alerts. Runs
all strategies in one process; an error in one run skips that run only. Default for a new run is
paper.

`engine.admin` holds the only sanctioned manual changes:

| Command | Effect |
|---|---|
| `pause [run]` | Pause one run, or everything; waits for the engine's acknowledgement |
| `resume [run]` | The reverse. Only available here, never from the dashboard |
| `correct-settlement <order>` | You give the result and a required note; fees and PnL are computed by `core`. Kalshi's own record is shown first, and a mismatch needs explicit confirmation |

The ledger may be read directly (`sqlite3 -readonly`). It is never written by hand.

**dashboard**: display. Reads the replicated ledger, never the live one. It can pause, never
resume, enable a run, switch a run to live or raise a budget: a compromised or buggy dashboard can
only stop trading. Turning things on is done by editing the runs config and restarting the engine,
or by `engine.admin resume`.

**discovery**: finding and validating strategies. Imports `strategies` so it validates the exact
code that would trade. A candidate starts as an experiment here and is promoted into `strategies/`
once it passes. Reads live results only through an export or the replica.

## Runs config

A strategy is code; a run is that code plus its numbers. The engine calls each enabled run's
strategy with that run's params. Several runs can share one strategy.

```toml
[[run]]
name     = "nba-favorite"
strategy = "favorite_band"        # which code
mode     = "paper"                # engine's
budget   = 0                      # engine's
params   = { low_cents = 0, high_cents = 0 }   # the strategy's, validated against its Params
```

The repo is public: it holds an example with placeholder values. The real file is untracked.

## Rules

Every rule is enforced by `make check`. There is no exception mechanism.

### A. Package dependencies

Two tools enforce this table. Our script checks each file's direct imports against an allowlist
per package ("imports only" means exactly this list). `import-linter` checks the safety-critical
rules indirectly too: if A imports B and B imports C, A is treated as importing C. That catches,
for example, `ledger.read` importing `ledger.write` and so handing it to the dashboard.
Imports within a package are always allowed directly.

| ID | Rule |
|---|---|
| A1 | `engine`, `dashboard`, `discovery` never import each other |
| A2 | Strategies never import each other |
| A3 | `core` imports none of our packages |
| A4 | `kalshi` imports only `core` |
| A5 | `ledger` imports only `core` |
| A6 | `strategies` import only `core` |
| A7 | `dashboard` imports only `core` and `ledger`, never `ledger.write` |
| A8 | `discovery` imports only `core`, `strategies`, `kalshi.read` |
| A9 | Only `engine` imports `kalshi.trade` |
| A10 | Only `engine` imports `ledger.write` |

### B. Third-party libraries (`scripts/gates/`)

Each package has an allowlist; any other import fails. Adding a library is a rule change.

| ID | Package | Allowed |
|---|---|---|
| B1 | `core` | an approved list of pure standard-library modules only (`dataclasses`, `typing`, `enum`, `math`, `decimal`, `fractions`, `datetime`, `zoneinfo`, `functools`, `itertools`, `collections`, `abc`, `json`, `re`, `statistics`, `bisect`, `heapq`, `operator`, `numbers`, `types`, `string`, `copy`, `hashlib`, `__future__`) |
| B2 | `strategies` | as `core`, plus `numpy` |
| B3 | `kalshi` | standard library, plus `requests`, `urllib3`, `cryptography` |
| B4 | `ledger` | standard library, plus `boto3` |
| B5 | `engine` | standard library, plus `apscheduler`, `requests`, `urllib3`, `cryptography`, `dotenv` |
| B6 | `dashboard` | standard library, plus `streamlit`, `pandas`, `dotenv` |
| B7 | `discovery` | standard library, plus `pandas`, `numpy`, `requests`, `matplotlib`, `dotenv` |
| B8 | all but `ledger` | no `sqlite3`: only the ledger talks to the database (tests excepted) |

Tests inside a package may also use `pytest`. `importlib` and `runpy` are banned everywhere (E1).

### C. Purity of `core` and `strategies` (`scripts/gates/`)

Imports alone cannot prove purity, so these calls are banned in both packages:

| ID | Banned |
|---|---|
| C1 | Files: `open`, `pathlib` reads and writes |
| C2 | Clock: `datetime.now`, `utcnow`, `today`, `time.time` |
| C3 | Randomness |
| C4 | Environment: `os.environ`, `getenv` |
| C5 | Output: `print`, `logging`. A strategy explains itself through its returned reason |
| C6 | `numpy` file and randomness functions (`np.random`, `np.load`, `np.save`, ...) |
| C7 | Strategy outputs are plain Python types. `core` types check exact types on creation |

The shared strategy test suite checks the behavior side: same input, same output.

### D. Configuration (`scripts/gates/`)

| ID | Rule |
|---|---|
| D1 | Only `engine`, `dashboard` and `discovery` read environment variables; every other package receives settings as arguments |
| D2 | Nothing reads settings at import time. Each app reads all its settings once at startup into one typed object, validates them, and passes pieces down |

### E. Repo-wide (`scripts/gates/`)

| ID | Rule |
|---|---|
| E1 | No dynamic imports (`importlib`, `__import__`) and no `sys.path` edits |
| E2 | Nothing imports `archive` |
| E3 | No exceptions: no `ignore_imports` in `.importlinter`, no skip comments in our checks |
| E4 | Every package under `src/trader/` has rules in `.importlinter`; a new package fails until it does |

### F. Tests

| ID | Rule |
|---|---|
| F1 | A package's unit tests live inside it and follow its rules, plus `pytest` |
| F2 | `tests/integration/` may import anything; nothing imports it |
| F3 | A self-test plants one violation per rule in a temporary copy and must see each one caught; it also checks what the hook guard blocks and allows |

### G. Protecting the rules

| ID | Rule |
|---|---|
| G1 | A Claude Code hook blocks agent edits to `.importlinter`, `scripts/gates/`, `Makefile`, `pyproject.toml`, `.claude/`, `.github/workflows/`, `.git/`, `CLAUDE.md` and this document. Rule changes come from a person |
| G2 | CI runs `make check` from the committed files |
| G3 | Agents cannot push, skip git hooks (`--no-verify`), force anything or change git config |
| G4 | Agents run with no Kalshi credentials and cannot read `.env`, key files or `data/` |

### H. Migration checks (`scripts/gates/`, removed when the migration ends)

| ID | Rule |
|---|---|
| H1 | Passing tests never fall below the baseline (1,091 on 2026-12-02: 996 app tests plus the gate self-tests). Tests may move; they may not vanish |
| H2 | Every commit on the migration branch starts with `move:` or `change:` |
| H3 | A `move:` commit only relocates code: after replacing module paths, the removed and added code are identical, ignoring import statements. Anything else fails |

## Where the checks run

`make check` is the single entry point. It runs the dependency rules, our checks and the tests,
and stops at the first failure. It needs no network or credentials. Docker image builds and
anything that calls Kalshi run separately in CI.

| Where | Runs | Purpose |
|---|---|---|
| Claude Code hook, after each Python edit | `make imports` (sections A to E, no tests) | Instant feedback to the agent |
| git pre-commit | `make check` | Blocks the commit |
| CI | `make check` | Backstop |

## Migration

Two phases, on the branch `restructure`:

- **Phase 1, structure.** The repo matches this layout and passes every rule, with behavior
  unchanged. Includes the moves, the read/trade client split, fee and PnL math into `core`,
  replication callbacks, settings loading under D1 and D2, and today's strategy functions moved
  into `strategies/favorite_band` as they are. Run by agents unattended.
- **Phase 2, behavior.** The new ledger columns and `settlement_corrections`, the runs config and
  multi-run engine loop, the positions-and-intents strategy contract, the C7 type checks and the
  admin commands. Run with a person reviewing, since these change data formats.

Steps:

1. Gates first, with empty packages. Every new package is under the rules from its first file.
   New packages never import the old ones; old ones may import new ones.
2. A commit either moves code or changes behavior, never both. Moves are proven by the existing
   tests.
3. Every commit passes `make check`. An old package is deleted once empty.
4. Order: `core`, `kalshi`, `ledger`, `strategies`, `engine`, `dashboard`, `discovery`.
   Dockerfiles and docs change with each step. CI is protected, so a person updates its module
   paths after phase 1; the branch is not pushed before then.
5. No live trading until the migration is complete. Schema changes land before the first real
   trade.

| Today | Goes to |
|---|---|
| `kalshi/client.py` | `kalshi/`, split into read and trade |
| `kalshi/config.py` | credentials read by `engine` (D1) and passed to the client; `dotenv` moves with it |
| `kalshi/preflight.py` | `engine/` |
| `nba_trading/strategy.py` | favorite logic and the implied ask to `strategies/favorite_band` (the implied ask reads Kalshi's orderbook JSON, so it is not `core` material until phase 2 gives orderbooks a `core` type); sizing and caps to `engine/` |
| `nba_trading/main.py` | `engine/`, split into cycle, orders, settlement, runner |
| `nba_trading/nba_scheduler.py` | `engine/`; the unused scoreboard functions are deleted in their own commit |
| `nba_trading/ledger.py` | `ledger/`; fee and PnL functions to `core` |
| `nba_trading/{portfolio,liveness,alerts,config}.py` | `engine/` |
| `nba_trading/control.py` | `ledger/control` |
| `nba_trading/replication/` | `ledger/replication`; its uses of `alerts` and `liveness` become callbacks passed in by the engine |
| `nba_trading/dashboard/` | `dashboard/` |
| `strategy_config.py` | the runs config |
| `misprice_discovery/` | `discovery/`; duplicated NBA schedule fetching merged |

`sportsbook_sourced/` was archived on 2026-12-01, before the migration.
