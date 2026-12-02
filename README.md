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
| `src/trader/ledger/` | The bot's SQLite record: schema and migrations (`schema`), the single-instance lock (`lock`), the writer (`write`, `Ledger`), the dashboard's read-only queries (`read`), the remote-pause channel (`control`) and snapshot replication to a bucket (`replication`). Takes paths, stores and callbacks as arguments. | imported by packages; command lines in `nba_trading/control.py` and `nba_trading/replication/` |
| `src/trader/strategies/` | Decision logic, one subpackage per strategy. `favorite_band`: implied ask, favorite, band check and limit price. Pure: no I/O, clock or logging. | imported by `nba_trading/main.py` |
| `src/trader/engine/` | The bot, as it moves in. So far: settings loaded from the environment on demand (`settings`), order sizing (`sizing`), push alerts and health pings (`alerts`), the bot-alive beacon (`liveness`), open lots and the drawdown peak (`portfolio`), the schedule from Kalshi's markets (`nba_scheduler`) and the read-only Kalshi checks (`preflight`). | imported by `nba_trading/main.py`; `python -m trader.engine.preflight` |
| `kalshi/` | Shared credentials (`config`), until the bot reads them through `trader.engine.settings`. No trading logic. | none |
| `nba_trading/` | NBA favorite-price-band bot, being prepared for live trading. The only package with real order placement; dry run by default, never yet run live. Read-only dashboard, order reconciliation, and the command lines for the remote pause and replication (the ledger itself is in `src/trader/ledger/`). See [`docs/architecture.md`](docs/architecture.md). | `python -m nba_trading.main [--live]` |
| `misprice_discovery/` | Sports research: dataset builders, in-game price data, and validation tools (walk-forward, null models, friction). | module-specific scripts |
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

- Run it (dry run): `python -m nba_trading.main`; dashboard: `streamlit run nba_trading/dashboard/app.py`
- Check the Kalshi endpoints (read-only): `python -m trader.engine.preflight`
- Architecture and write policies: [`docs/system-architecture.md`](docs/system-architecture.md)
- AWS setup (S3 buckets, IAM keys, EC2 server): [`docs/aws-setup.md`](docs/aws-setup.md)
- Deploying the backend to a server: [`docs/deployment.md`](docs/deployment.md)
- Deploying the dashboard on a separate host: [`docs/frontend-deployment.md`](docs/frontend-deployment.md)
