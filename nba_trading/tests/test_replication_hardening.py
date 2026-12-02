"""Design section 11.6 (replication side): the bucket prefix resolves the same everywhere the
environment is read. No network: a fake S3 client."""

import pytest

from nba_trading.replication.store import store_from_env
from trader.ledger.replication.store import DEFAULT_PREFIX
from trader.ledger.tests.test_replication_store import FakeS3Client


# --- F6: prefix ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("extra", [{}, {"REPLICATION_PREFIX": ""}, {"REPLICATION_PREFIX": "   "},
                                   {"REPLICATION_PREFIX": "/"}, {"REPLICATION_PREFIX": "kalshi-bot/"}])
def test_blank_prefix_resolves_to_the_default_everywhere(extra):
    env = dict({"REPLICATION_BUCKET": "b"}, **extra)
    # bot / replicator / frontend each call store_from_env with the same variables
    keys = set()
    for _ in range(3):
        s = _from_env_with_fake_client(env)
        keys.add(s._k("control/pause.json"))
    assert keys == {DEFAULT_PREFIX + "control/pause.json"}


def _from_env_with_fake_client(env):
    import nba_trading.replication.store as st
    orig = st.S3Store.__init__

    def init(self, bucket, prefix="", **kw):
        kw["client"] = FakeS3Client()
        orig(self, bucket, prefix, **kw)

    st.S3Store.__init__ = init
    try:
        return st.store_from_env(env=env)
    finally:
        st.S3Store.__init__ = orig


def test_custom_prefix_is_kept_and_disabled_stays_none():
    assert _from_env_with_fake_client({"REPLICATION_BUCKET": "b", "REPLICATION_PREFIX": "mine"}).prefix == "mine/"
    assert store_from_env(env={}) is None
    assert store_from_env(env={"REPLICATION_PREFIX": ""}) is None
