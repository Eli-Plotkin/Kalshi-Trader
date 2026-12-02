"""Restore command line (nba_trading/replication/restore.py): summary and exit codes."""

from __future__ import annotations

import io

from nba_trading.replication import restore
from trader.ledger.tests.test_replication_restore import world  # noqa: F401  (fixture)


def test_cli_prints_a_summary_and_exit_codes(world, monkeypatch):
    store, src, target = world
    monkeypatch.setenv("REPLICATION_LOCAL_DIR", store.root)
    monkeypatch.delenv("REPLICATION_BUCKET", raising=False)
    out = io.StringIO()
    assert restore.main(["--to", str(target)], out=out) == 0
    text = out.getvalue()
    assert "Restored" in text and "OLD server is stopped" in text
    out2 = io.StringIO()
    assert restore.main(["--to", str(target)], out=out2) == 1     # now exists: refused
    assert "RESTORE REFUSED" in out2.getvalue()


def test_cli_without_replication_configured(monkeypatch, tmp_path):
    for k in ("REPLICATION_LOCAL_DIR", "REPLICATION_BUCKET"):
        monkeypatch.delenv(k, raising=False)
    out = io.StringIO()
    assert restore.main(["--to", str(tmp_path / "l.sqlite")], out=out) == 2
    assert "not configured" in out.getvalue()
