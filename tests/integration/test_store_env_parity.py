"""The engine and the dashboard each build their stores from the same variables (each has its own
copy, since neither may import the other). They must resolve every configuration to the same store:
otherwise the dashboard would read, or pause through, a different bucket than the bot uses."""

from __future__ import annotations

import sys

import pytest

from trader.dashboard import stores as dashboard_stores
from trader.engine import replicate as engine_stores
from trader.ledger.replication.store import LocalDirStore, S3Store

ENVS = [
    {},
    {"REPLICATION_PREFIX": "p"},
    {"REPLICATION_LOCAL_DIR": "{tmp}/r"},
    {"REPLICATION_LOCAL_DIR": "  ", "REPLICATION_BUCKET": "b"},
    {"REPLICATION_BUCKET": "b", "REPLICATION_PREFIX": "/"},
    {"REPLICATION_BUCKET": "b", "REPLICATION_PREFIX": "x/y", "REPLICATION_ENDPOINT": "https://e",
     "REPLICATION_REGION": "auto", "REPLICATION_ACCESS_KEY_ID": "AK", "REPLICATION_SECRET_ACCESS_KEY": "SK"},
    {"CONTROL_LOCAL_DIR": "{tmp}/c", "REPLICATION_LOCAL_DIR": "{tmp}/r"},
    {"CONTROL_LOCAL_DIR": " ", "REPLICATION_BUCKET": "b"},
    {"CONTROL_BUCKET": "ctl", "CONTROL_PREFIX": "cp", "CONTROL_ACCESS_KEY_ID": "CK",
     "CONTROL_SECRET_ACCESS_KEY": "CS", "REPLICATION_BUCKET": "data"},
]


@pytest.fixture()
def boto(monkeypatch):
    calls = []

    class FakeBoto3:
        @staticmethod
        def client(name, **kw):
            calls.append(dict(kw, service=name))
            return object()

    monkeypatch.setitem(sys.modules, "boto3", FakeBoto3)
    return calls


def _describe(store, boto_calls):
    if store is None:
        return None
    if isinstance(store, LocalDirStore):
        return ("local", str(store.root))
    assert isinstance(store, S3Store)
    return ("s3", store.bucket, store.prefix, boto_calls[-1])


@pytest.mark.parametrize("env", ENVS)
def test_engine_and_dashboard_build_the_same_stores(env, boto, tmp_path):
    env = {k: v.format(tmp=tmp_path) for k, v in env.items()}       # local dirs live in tmp
    for build in ("store_from_env", "control_store_from_env"):
        engine = _describe(getattr(engine_stores, build)(env=env), boto)
        dashboard = _describe(getattr(dashboard_stores, build)(env=env), boto)
        assert engine == dashboard, (build, env)
