"""The dashboard's stores, built from environment variables (docs/design-replication.md section 8).

* ``store_from_env`` builds the DATA store (the ledger snapshots) from the REPLICATION_* variables.
* ``control_store_from_env`` builds the remote-pause CONTROL store from CONTROL_* (else REPLICATION_*).

The engine reads the same variables for itself (trader.engine.replicate); the dashboard may not
import the engine (rule A1), so it has its own copy. Each returns a ``LocalDirStore`` or ``S3Store``
from trader.ledger.replication.store, or None when nothing is configured. Variables are read when a
function is called, never at import (rule D2).
"""

from __future__ import annotations

import os

from trader.ledger.replication.store import DEFAULT_PREFIX, LocalDirStore, S3Store


def store_from_env(prefix_env="REPLICATION", env=None):
    """Build the store described by ``<prefix_env>_*`` variables.

    Returns ``None`` when it is not configured (no ``<P>_LOCAL_DIR`` and no ``<P>_BUCKET``).
    """
    env = os.environ if env is None else env

    def get(name, default=""):
        return (env.get(f"{prefix_env}_{name}", default) or "").strip()

    local_dir = get("LOCAL_DIR")
    if local_dir:
        return LocalDirStore(local_dir)
    bucket = get("BUCKET")
    if not bucket:
        return None
    prefix = get("PREFIX")
    if not prefix.strip("/ "):                        # empty / blank / "/" -> the default, never "no prefix"
        prefix = DEFAULT_PREFIX
    return S3Store(
        bucket,
        prefix=prefix,
        endpoint_url=get("ENDPOINT") or None,
        region=get("REGION") or None,
        access_key_id=get("ACCESS_KEY_ID") or None,
        secret_access_key=get("SECRET_ACCESS_KEY") or None,
    )


def any_env_set(env, *names) -> bool:
    """True when any of the variables ``names`` holds a non-blank value in ``env``."""
    return any((env.get(n) or "").strip() for n in names)


def control_store_from_env(env=None):
    """The control-channel store (docs/design-replication.md section 11.1): the ``CONTROL_*`` variables
    when CONTROL_BUCKET or CONTROL_LOCAL_DIR is set, else the ``REPLICATION_*`` store. None when
    neither is configured."""
    env = os.environ if env is None else env
    if any_env_set(env, "CONTROL_BUCKET", "CONTROL_LOCAL_DIR"):
        return store_from_env("CONTROL", env)
    return store_from_env("REPLICATION", env)
