"""The remote pause is a LATCH: written once to the local file, acknowledged, never cleared remotely;
reads are bounded and the first read cannot hang. Also the ledger's kv liveness stamp.
(docs/design-replication.md sections 11.1 and 11.4). Fakes and tmp dirs only: no network."""

from __future__ import annotations

import os
import threading
import time

import pytest

from trader.ledger.write import Ledger
from trader.ledger import control
from trader.ledger.tests.test_control import FakeStore, kill_switch  # noqa: F401  (kill_switch is a fixture)


def _poller(store, kill_switch, events=None):
    ev = events if events is not None else []
    return control.ControlPoller(store, kill_switch, interval=999, on_event=lambda *a: ev.append(a)), ev


# ------------------------------------------------------------------ F1: the latch (reviewer R1)

def test_latch_file_and_ack_written_on_first_paused_read(kill_switch):
    s = FakeStore()
    p, _ = _poller(s, kill_switch)
    control.request_pause(s, by="dashboard", reason="odd\nfills")
    assert not os.path.exists(kill_switch)
    p.poll_once()
    note = open(kill_switch).read()
    assert "dashboard" in note and "requested_at" in note and "latched at" in note
    assert "odd fills" in note                                  # one line: no injection of extra fields
    ack = control.read_ack(s)
    assert ack["latched"] is True and ack["by"] == "bot" and ack["acked_at"]
    assert ack["pause_requested_at"] == control.read_pause(s)["requested_at"]
    assert not [f for f in os.listdir(os.path.dirname(kill_switch)) if f.endswith(".tmp")]


def test_repause_after_resume_latches_again_and_acks_again(kill_switch):
    s = FakeStore()
    p, _ = _poller(s, kill_switch)
    control.request_pause(s, by="a")
    p.poll_once()
    control.clear_pause(s)
    control.clear_ack(s)
    os.remove(kill_switch)
    p.poll_once()
    assert not p.remote_paused
    control.request_pause(s, by="b")
    p.poll_once()
    assert p.remote_paused and os.path.exists(kill_switch) and control.read_ack(s) is not None


def test_ack_failure_is_retried_on_the_next_poll(kill_switch):
    s = FakeStore()
    p, _ = _poller(s, kill_switch)
    control.request_pause(s, by="a")
    real_put = s.put_bytes

    def flaky(key, data):
        if key == control.ACK_KEY:
            raise ConnectionError("put denied")
        return real_put(key, data)
    s.put_bytes = flaky
    p.poll_once()
    assert p.remote_paused and control.ACK_KEY not in s.data     # latched even though the ack failed
    s.put_bytes = real_put
    p.poll_once()
    assert control.read_ack(s) is not None


def test_read_ack_semantics():
    s = FakeStore()
    assert control.read_ack(s) is None
    control.write_ack(s, "2026-10-29T00:00:00+00:00")
    assert control.read_ack(s)["pause_requested_at"] == "2026-10-29T00:00:00+00:00"
    s.data[control.ACK_KEY] = b"[1]"
    with pytest.raises(ValueError):
        control.read_ack(s)
    s.down = True
    with pytest.raises(ConnectionError):
        control.read_ack(s)


# ------------------------------------------------------------------ F4: bounded reads (reviewer R11)

def test_reads_pass_the_cap_and_oversized_is_unreadable_not_unpaused(kill_switch):
    seen = []

    class Capped(FakeStore):
        def get_bytes(self, key, max_bytes=None):
            seen.append(max_bytes)
            return super().get_bytes(key, max_bytes=max_bytes)

    s = Capped()
    s.data[control.KEY] = b'{"paused": false, "pad": "' + b"A" * 10_000_000 + b'"}'
    p, _ = _poller(s, kill_switch)
    p.poll_once()
    assert seen and seen[0] == control._max_bytes() <= 65536
    assert p.verified is False and p.last_error and not p.remote_paused


def test_store_without_the_max_bytes_keyword_is_still_bounded():
    class Plain:
        def __init__(self):
            self.data = {control.KEY: b'{"paused": false, "pad": "' + b"A" * 100_000 + b'"}'}

        def get_bytes(self, key):
            return self.data.get(key)

    with pytest.raises(ValueError):
        control.read_pause(Plain())


def test_first_poll_is_bounded_when_the_store_hangs(kill_switch):
    release = threading.Event()

    class Hung:
        def get_bytes(self, key, max_bytes=None):
            release.wait(30)
            return None

    p, _ = _poller(Hung(), kill_switch)
    t0 = time.monotonic()
    assert p.first_poll(0.2) is False
    assert time.monotonic() - t0 < 5 and p.verified is False
    release.set()


# ------------------------------------------------------------------ liveness (11.4)

def test_ledger_touch_alive_and_get_alive():
    led = Ledger(":memory:")
    assert led.get_alive() is None
    ts = led.touch_alive()
    assert led.get_alive() == ts and ts.endswith("+00:00")
    assert led.conn.execute("SELECT COUNT(*) FROM kv WHERE key='bot_alive_at'").fetchone()[0] == 1
    led.touch_alive()
    assert led.conn.execute("SELECT COUNT(*) FROM kv WHERE key='bot_alive_at'").fetchone()[0] == 1
