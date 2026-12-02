"""Publisher command line (nba_trading/replication/publisher.py): exit codes, healthcheck, callbacks."""

import json

from trader.engine import alerts
from nba_trading.replication import publisher as pubmod
from trader.ledger.replication import snapshot as snap
from trader.ledger.replication.store import LocalDirStore
from trader.ledger.tests.test_replication_publisher import env  # noqa: F401  (fixture)


def test_cli_once_publishes_to_local_dir(env, monkeypatch, tmp_path):
    bucket = tmp_path / "cli-bucket"
    monkeypatch.setenv("REPLICATION_LOCAL_DIR", str(bucket))
    monkeypatch.delenv("REPLICATION_BUCKET", raising=False)
    assert pubmod.main(["--once", "--db", env.db]) == 0
    assert snap.read_manifest(LocalDirStore(bucket)).seq == 1


def test_cli_disabled_and_failure_exit_codes(env, monkeypatch, tmp_path):
    monkeypatch.delenv("REPLICATION_LOCAL_DIR", raising=False)
    monkeypatch.delenv("REPLICATION_BUCKET", raising=False)
    assert pubmod.main(["--once", "--db", env.db]) == 2
    monkeypatch.setenv("REPLICATION_LOCAL_DIR", str(tmp_path / "b2"))
    assert pubmod.main(["--once", "--db", str(tmp_path / "missing.sqlite")]) == 1


def test_cli_loop_sends_alerts_and_reads_the_liveness_beacon(env, monkeypatch, tmp_path):
    """The bot-side wiring of the publisher's callbacks: alerts go to alerts.notify and the liveness
    stamp comes from the bot's beacon file."""
    seen = {}
    monkeypatch.setenv("REPLICATION_LOCAL_DIR", str(tmp_path / "loop-bucket"))
    monkeypatch.delenv("REPLICATION_BUCKET", raising=False)
    monkeypatch.setattr(pubmod, "run_forever", lambda store, db_path, **kw: seen.update(kw))
    assert pubmod.main(["--db", env.db]) == 0
    assert seen["on_alert"] is alerts.notify and seen["read_alive"] is pubmod.read_beacon


def test_cli_loop_gives_alerts_the_bot_settings_without_kalshi_credentials(env, monkeypatch, tmp_path):
    from trader.engine.settings import Settings
    monkeypatch.setenv("REPLICATION_LOCAL_DIR", str(tmp_path / "loop-bucket"))
    monkeypatch.delenv("REPLICATION_BUCKET", raising=False)
    monkeypatch.setenv("ALERT_MIN_LEVEL", "WARNING")
    for k in ("API_KEY_ID", "PRIVATE_KEY_PATH"):            # the replicator container has none
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(alerts, "_settings", None)
    monkeypatch.setattr(pubmod, "run_forever", lambda store, db_path, **kw: None)
    assert pubmod.main(["--db", env.db]) == 0
    assert isinstance(alerts._settings, Settings) and alerts._settings.ALERT_MIN_LEVEL == "WARNING"


def test_cli_healthcheck(env, monkeypatch, tmp_path):
    status = tmp_path / "s.json"
    monkeypatch.setenv("REPLICATION_STATUS_FILE", str(status))
    assert pubmod.main(["--healthcheck"]) == 1
    status.write_text(json.dumps({"last_success_at": snap.iso(snap.utcnow())}))
    assert pubmod.main(["--healthcheck"]) == 0
    status.write_text(json.dumps({"last_success_at": "2020-01-01T00:00:00+00:00"}))
    assert pubmod.main(["--healthcheck"]) == 1
