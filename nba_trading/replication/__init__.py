"""Ledger replication, bot side: the command lines and the stores built from the environment.

The replication itself (store, snapshot, publisher, subscriber, restore) is trader.ledger.replication;
see docs/design-replication.md. Submodules here: store (store_from_env, control_store_from_env),
publisher (CLI), restore (CLI).
"""
