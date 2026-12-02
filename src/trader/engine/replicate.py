"""Stores built from environment variables (docs/design-replication.md section 8).

* ``store_from_env`` builds a ``LocalDirStore`` or ``S3Store`` (trader.ledger.replication.store) from
  ``<PREFIX>_*`` variables, REPLICATION_* by default.
* ``control_store_from_env`` builds the remote-pause control store from CONTROL_* (else REPLICATION_*).
* ``build_store`` is the control store if one is configured, else None (the bot and the admin
  command line use it).
"""

from __future__ import annotations

import os

from trader.ledger.replication.store import DEFAULT_PREFIX, LocalDirStore, S3Store


# --- environment ---------------------------------------------------------------------------------

def store_from_env(prefix_env="REPLICATION", env=None):
    """Build the store described by ``<prefix_env>_*`` variables (docs/design-replication.md section 8).

    Returns ``None`` when replication is not configured (no ``<P>_LOCAL_DIR`` and no ``<P>_BUCKET``);
    callers treat None as "replication disabled".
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
    (CONTROL_BUCKET, CONTROL_PREFIX, CONTROL_ENDPOINT, CONTROL_REGION, CONTROL_ACCESS_KEY_ID,
    CONTROL_SECRET_ACCESS_KEY, CONTROL_LOCAL_DIR) when CONTROL_BUCKET or CONTROL_LOCAL_DIR is set, else
    the ``REPLICATION_*`` store. None when neither is configured."""
    env = os.environ if env is None else env
    if any_env_set(env, "CONTROL_BUCKET", "CONTROL_LOCAL_DIR"):
        return store_from_env("CONTROL", env)
    return store_from_env("REPLICATION", env)


def store_configured(env=None) -> bool:
    env = os.environ if env is None else env
    return any_env_set(env, "CONTROL_BUCKET", "CONTROL_LOCAL_DIR", "REPLICATION_BUCKET", "REPLICATION_LOCAL_DIR")


def build_store():
    """Return the control store described by the environment, or None if none is configured.
    Exceptions from building the store propagate."""
    if not store_configured():
        return None
    return control_store_from_env()
