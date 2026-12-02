"""The bot-alive beacon file: path, atomic write, tolerant read."""

from __future__ import annotations

import json
import os

from trader.engine import liveness


def test_touch_and_read_round_trip(tmp_path):
    p = liveness.alive_path(str(tmp_path / "nba_ledger.sqlite"))
    assert os.path.basename(p) == "bot_alive.json" and os.path.dirname(p) == str(tmp_path)
    stamp = liveness.touch(p)
    assert liveness.read(p) == stamp
    assert not [f for f in os.listdir(tmp_path) if ".tmp-" in f]          # atomic: no temp leftovers


def test_read_tolerates_missing_garbage_and_oversized(tmp_path):
    p = str(tmp_path / "bot_alive.json")
    assert liveness.read(p) is None
    open(p, "w").write("not json")
    assert liveness.read(p) is None
    open(p, "w").write(json.dumps({"alive_at": "not a date"}))
    assert liveness.read(p) is None
    open(p, "w").write(json.dumps({"alive_at": "2026-10-29T18:00:00+00:00", "pad": "x" * 5000}))
    assert liveness.read(p) is None
