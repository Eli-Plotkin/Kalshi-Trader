# Kalshi-Trader

Finds and trades statistically profitable edges in Kalshi sports markets. The active strategy is
the pre-game favorite-price-band bot (`nba_trading/`, being prepared for live trading in the
cloud).

The repo is being restructured into the layout described in
[`docs/repo-structure.md`](docs/repo-structure.md): separate packages for shared math, the
exchange client, strategies, the ledger, the engine, the dashboard and research, with the
dependencies between them enforced by automated checks. Until that is done, the packages below
are the current code.

## Packages

| Package | What it is | Entry point |
| --- | --- | --- |
| `src/trader/kalshi/` | Signed-request HTTP client: shared session and signing (`session`), JSON conversions (`convert`), read-only endpoints (`read`, `KalshiReader`) and order placement (`trade`, `KalshiClient`). Credentials arrive as arguments. | imported by packages |
| `src/trader/ledger/` | The bot's SQLite record: schema and migrations (`schema`), the single-instance lock (`lock`), the writer (`write`, `Ledger`), the dashboard's read-only queries (`read`), the remote-pause channel (`control`) and snapshot replication to a bucket (`replication`). Takes paths, stores and callbacks as arguments. | imported by packages; command lines in `trader.engine` (`admin`, `publish`, `restore`) |
| `src/trader/strategies/` | Decision logic, one subpackage per strategy. `favorite_band`: implied ask, favorite, band check and limit price. Pure: no I/O, clock or logging. | imported by `trader.engine.cycle` |
| `src/trader/engine/` | The NBA favorite-price-band bot. The only package with real order placement; dry run by default, never yet run live. Startup and the run loop (`runner`), the daily plan (`planner`), one decision pass per game (`cycle`), order follow-up and reconciliation (`orders`), `settlement`, the periodic `health` job, local and remote pause (`killswitch`), ledger writes (`records`), shared run state (`state`), settings read once at startup (`settings`), sizing, alerts, the bot-alive beacon, open lots and the drawdown peak (`portfolio`), the schedule from Kalshi's markets (`nba_scheduler`), and the command lines for the pause (`admin`), replication (`publish`, `restore`, with the stores built from the environment in `replicate`) and the read-only Kalshi checks (`preflight`). See [`docs/architecture.md`](docs/architecture.md). | `python -m trader.engine [--live]`; `python -m trader.engine.admin`, `.publish`, `.restore`, `.preflight` |
| `kalshi/` | The old credentials module (`config`). Nothing runs it: the bot reads its credentials through `trader.engine.settings`; only the settings parity test still compares against it. | none |
| `src/trader/dashboard/` | The read-only Streamlit dashboard (`app`): local mode reads the ledger file, remote mode syncs the replica from a bucket (`remote`, with the stores built from the environment in `stores`) behind a password (`auth`). Its only controls are the local kill-switch toggle and the remote pause request. Settings read per run (`settings`). Imports only `trader.core` and `trader.ledger`. | `streamlit run src/trader/dashboard/app.py` (with `src` on `PYTHONPATH`) |
| `nba_trading/` | The old settings module (`config`). Nothing runs it; only the settings parity tests still compare against it. | none |
| `src/trader/discovery/` | Sports research: dataset builders (NBA schedules fetched once, in `nba_schedule`), in-game price data, and validation tools (walk-forward, null models, friction). Default band and sport read per run (`settings`). Figures are written next to the code. | `python -m trader.discovery.<script>`, e.g. `python -m trader.discovery.edge_validation` |
| `archive/` | Retired experiments (LLM trader, non-sports research, sportsbook-odds scanner), untested, kept for reuse. See [`archive/README.md`](archive/README.md). | none |

## Quick Start

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
export PYTHONPATH=src:.   # the trader package lives under src/ (pytest sets this itself)
```

Run the tests:

```bash
pytest -q
```

## NBA Bot Status

`nba_trading/` buys the favorite before tip-off when its YES ask is inside a configurable price band, sized
as a fraction of equity (the repo ships neutral placeholder values; set your own in `.env`). It has run only as a dry run; **it has never placed a real
order**, and the band is a hypothesis being tested live, not a proven edge. The pieces that exist
and are tested: equity-based drawdown breaker, exposure cap, kill switch,
bounded retries of failed reads (never of orders), order reconciliation that asks Kalshi instead of
guessing after a timeout, settlement from Kalshi's actual fills, an SQLite ledger, a read-only
Streamlit dashboard that can run on a separate host (it reads ledger snapshots from a private bucket, refreshed every ~10 s, and can only *request* a pause, which the bot latches), alerts, and Docker deployment files (not yet built or run).

What is not done: a real order has never gone through, the field names in real Kalshi fill/order/
position responses are unverified, and live trading needs an eligible, funded account that has
completed Kalshi's own location verification.

- Run it (dry run): `python -m trader.engine`; dashboard: `streamlit run src/trader/dashboard/app.py`
- Check the Kalshi endpoints (read-only): `python -m trader.engine.preflight`
- Architecture and write policies: [`docs/system-architecture.md`](docs/system-architecture.md)
- AWS setup (S3 buckets, IAM keys, EC2 server): [`docs/aws-setup.md`](docs/aws-setup.md)
- Deploying the backend to a server: [`docs/deployment.md`](docs/deployment.md)
- Deploying the dashboard on a separate host: [`docs/frontend-deployment.md`](docs/frontend-deployment.md)
