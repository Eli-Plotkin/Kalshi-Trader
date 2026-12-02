"""Stores built from the environment (nba_trading/replication/store.py)."""

import sys

from nba_trading.replication.store import store_from_env
from trader.ledger.replication.store import LocalDirStore, S3Store
from trader.ledger.tests.test_replication_store import FakeS3Client


# --- store_from_env ------------------------------------------------------------------------------

def test_store_from_env_disabled_local_and_s3(tmp_path, monkeypatch):
    assert store_from_env(env={}) is None
    s = store_from_env(env={"REPLICATION_LOCAL_DIR": str(tmp_path / "b")})
    assert isinstance(s, LocalDirStore)

    captured = {}

    class FakeBoto3:
        @staticmethod
        def client(name, **kw):
            captured.update(kw)
            return FakeS3Client()

    monkeypatch.setitem(sys.modules, "boto3", FakeBoto3)
    s = store_from_env(env={"REPLICATION_BUCKET": "bkt", "REPLICATION_ENDPOINT": "https://e",
                            "REPLICATION_REGION": "auto", "REPLICATION_ACCESS_KEY_ID": "AK",
                            "REPLICATION_SECRET_ACCESS_KEY": "SK"})
    assert isinstance(s, S3Store) and s.bucket == "bkt" and s.prefix == "kalshi-bot/"
    assert captured["endpoint_url"] == "https://e"
    s = store_from_env(env={"REPLICATION_BUCKET": "bkt", "REPLICATION_PREFIX": "x/y"})
    assert s.prefix == "x/y/"
    s = store_from_env("CTRL", env={"CTRL_BUCKET": "bkt"})
    assert s.bucket == "bkt"
