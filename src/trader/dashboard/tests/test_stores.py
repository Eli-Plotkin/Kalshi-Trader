"""The dashboard's stores built from the environment (src/trader/dashboard/stores.py).

The same cases as the engine's copy (trader.engine.replicate), so the two read the variables alike."""

from __future__ import annotations

import sys

import pytest

from trader.dashboard import stores
from trader.dashboard.stores import control_store_from_env, store_from_env
from trader.ledger.replication.store import DEFAULT_PREFIX, LocalDirStore, S3Store


@pytest.fixture()
def boto(monkeypatch):
    """A fake boto3: records the client arguments, never touches the network."""
    captured = {}

    class FakeBoto3:
        @staticmethod
        def client(name, **kw):
            captured.update(kw, service=name)
            return object()

    monkeypatch.setitem(sys.modules, "boto3", FakeBoto3)
    return captured


def test_store_from_env_disabled_local_and_s3(tmp_path, boto):
    assert store_from_env(env={}) is None
    assert isinstance(store_from_env(env={"REPLICATION_LOCAL_DIR": str(tmp_path / "b")}), LocalDirStore)
    s = store_from_env(env={"REPLICATION_BUCKET": "bkt", "REPLICATION_ENDPOINT": "https://e",
                            "REPLICATION_REGION": "auto", "REPLICATION_ACCESS_KEY_ID": "AK",
                            "REPLICATION_SECRET_ACCESS_KEY": "SK"})
    assert isinstance(s, S3Store) and s.bucket == "bkt" and s.prefix == "kalshi-bot/"
    assert boto["service"] == "s3" and boto["endpoint_url"] == "https://e"
    assert store_from_env(env={"REPLICATION_BUCKET": "bkt", "REPLICATION_PREFIX": "x/y"}).prefix == "x/y/"
    assert store_from_env("CTRL", env={"CTRL_BUCKET": "bkt"}).bucket == "bkt"


@pytest.mark.parametrize("extra", [{}, {"REPLICATION_PREFIX": ""}, {"REPLICATION_PREFIX": "   "},
                                   {"REPLICATION_PREFIX": "/"}, {"REPLICATION_PREFIX": "kalshi-bot/"}])
def test_blank_prefix_resolves_to_the_default(extra, boto):
    s = store_from_env(env=dict({"REPLICATION_BUCKET": "b"}, **extra))
    assert s._k("control/pause.json") == DEFAULT_PREFIX + "control/pause.json"


def test_prefix_alone_is_not_a_store():
    assert store_from_env(env={"REPLICATION_PREFIX": "mine"}) is None


def test_the_process_environment_is_read_at_call_time(tmp_path, monkeypatch):
    monkeypatch.delenv("REPLICATION_BUCKET", raising=False)
    monkeypatch.setenv("REPLICATION_LOCAL_DIR", str(tmp_path / "late"))
    assert isinstance(store_from_env(), LocalDirStore)


def test_control_store_prefers_control_vars_then_falls_back(tmp_path):
    c, r = tmp_path / "c", tmp_path / "r"
    store = control_store_from_env({"CONTROL_LOCAL_DIR": str(c), "REPLICATION_LOCAL_DIR": str(r)})
    store.put_bytes("control/x", b"1")
    assert (c / "control" / "x").exists() and not (r / "control").exists()
    control_store_from_env({"REPLICATION_LOCAL_DIR": str(r)}).put_bytes("control/y", b"1")
    assert (r / "control" / "y").exists()
    assert control_store_from_env({}) is None
    blank = control_store_from_env({"CONTROL_LOCAL_DIR": "  ", "REPLICATION_LOCAL_DIR": str(r)})
    blank.put_bytes("control/z", b"1")
    assert (r / "control" / "z").exists()                         # blank CONTROL_* means "not set"


def test_control_store_s3_uses_the_control_variables(monkeypatch):
    captured = {}

    def fake_store_from_env(prefix_env="REPLICATION", env=None):
        captured["prefix_env"], captured["env"] = prefix_env, env
        return object()
    monkeypatch.setattr(stores, "store_from_env", fake_store_from_env)
    env_ = {"CONTROL_BUCKET": "ctl", "REPLICATION_BUCKET": "data"}
    control_store_from_env(env_)
    assert captured["prefix_env"] == "CONTROL" and captured["env"] is env_
    control_store_from_env({"REPLICATION_BUCKET": "data"})
    assert captured["prefix_env"] == "REPLICATION"
