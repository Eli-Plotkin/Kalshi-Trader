"""Remote pause (trader.ledger.control): the pause documents, the latch and the poller.

Everything uses an in-memory fake store and an injected clock: no network, no sleeping."""

from __future__ import annotations

import inspect
import json
import os
import threading

import pytest

from trader.ledger import control


class FakeStore:
    def __init__(self):
        self.data = {}
        self.down = False

    def _check(self):
        if self.down:
            raise ConnectionError("bucket unreachable")

    def put_bytes(self, key, data):
        self._check()
        self.data[key] = bytes(data)

    def get_bytes(self, key, max_bytes=None):
        self._check()
        raw = self.data.get(key)
        if raw is not None and max_bytes is not None and len(raw) > max_bytes:
            raise ValueError(f"{key} too large")
        return raw

    def delete(self, key):
        self._check()
        self.data.pop(key, None)


@pytest.fixture()
def kill_switch(tmp_path):
    """The local kill-switch file the poller latches into (never the repo's STOP_TRADING)."""
    return str(tmp_path / "STOP_TRADING")


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def _poller(store, kill_switch, clock=None, events=None, **kw):
    ev = events if events is not None else []
    return control.ControlPoller(store, kill_switch, interval=30, alert_after=kw.pop("alert_after", 300),
                                 clock=clock or Clock(), on_event=lambda *a: ev.append(a), **kw), ev


# ---------------------------------------------------------------- store documents

def test_request_read_clear_round_trip():
    s = FakeStore()
    assert control.read_pause(s) is None
    control.request_pause(s, by="dash", reason="odd fills")
    doc = control.read_pause(s)
    assert doc["paused"] is True and doc["by"] == "dash" and doc["reason"] == "odd fills"
    assert doc["requested_at"].endswith("+00:00")
    assert control.KEY == "control/pause.json" and control.KEY in s.data
    control.clear_pause(s)
    assert control.read_pause(s) is None and control.KEY not in s.data
    control.clear_pause(s)                                   # clearing twice is fine


def test_read_pause_false_document_is_none():
    s = FakeStore()
    s.data[control.KEY] = json.dumps({"paused": False}).encode()
    assert control.read_pause(s) is None


@pytest.mark.parametrize("raw", [b"{not json", b"", b"\xff\xfe", b"[]", b'{"paused": "yes"}', b'{"x": 1}', b'null'])
def test_corrupt_document_raises_not_silently_unpaused(raw):
    s = FakeStore()
    s.data[control.KEY] = raw
    with pytest.raises(ValueError):
        control.read_pause(s)


def test_read_pause_raises_on_transport_error():
    s = FakeStore()
    s.down = True
    with pytest.raises(ConnectionError):
        control.read_pause(s)


# ---------------------------------------------------------------- poller state machine

def test_poller_follows_pause_and_keeps_state_through_an_outage(kill_switch):
    s = FakeStore()
    p, events = _poller(s, kill_switch)
    p.poll_once()
    assert p.remote_paused is False and p.last_ok_at is not None and p.last_error is None
    control.request_pause(s, by="dash", reason="x")
    p.poll_once()
    assert p.remote_paused is True
    s.down = True
    p.poll_once()
    p.poll_once()
    assert p.remote_paused is True                           # outage does NOT un-pause
    assert "ConnectionError" in p.last_error
    s.down = False
    p.poll_once()
    assert p.remote_paused is True and p.last_error is None
    control.clear_pause(s)                                   # remote clear alone does NOT un-pause (latch)
    p.poll_once()
    assert p.remote_paused is True and os.path.exists(kill_switch)
    os.remove(kill_switch)                                   # an admin resume: remote gone AND file gone
    p.poll_once()
    assert p.remote_paused is False


def test_failure_before_any_success_stays_unpaused_but_is_recorded(kill_switch):
    s = FakeStore()
    s.down = True
    p, _ = _poller(s, kill_switch)
    p.poll_once()
    assert p.remote_paused is False and p.last_ok_at is None and "unreachable" in p.last_error


def test_corrupt_file_keeps_last_state_and_records_error(kill_switch):
    s = FakeStore()
    p, _ = _poller(s, kill_switch)
    control.request_pause(s, by="dash")
    p.poll_once()
    assert p.remote_paused is True
    s.data[control.KEY] = b"{garbage"
    p.poll_once()
    assert p.remote_paused is True and "not valid JSON" in p.last_error
    # and a corrupt file with no earlier pause is not "paused" but IS reported as an error
    p2, _ = _poller(s, kill_switch)
    p2.poll_once()
    assert p2.remote_paused is False and p2.last_error


def test_pause_events_once_per_transition(kill_switch):
    s = FakeStore()
    p, events = _poller(s, kill_switch)
    p.poll_once()
    assert events == []
    control.request_pause(s, by="dash", reason="because")
    for _ in range(4):
        p.poll_once()
    crit = [e for e in events if e[1] == "remote_pause_requested"]
    assert len(crit) == 1 and crit[0][0] == "CRITICAL" and "dash" in crit[0][2] and "because" in crit[0][2]
    control.clear_pause(s)                                   # tampering: visible once, never a clear
    p.poll_once()
    p.poll_once()
    assert [e[1] for e in events].count("remote_pause_clear_ignored") == 1
    assert [e[1] for e in events].count("remote_pause_cleared") == 0 and p.remote_paused
    os.remove(kill_switch)                                   # admin resume
    p.poll_once()
    p.poll_once()
    assert [e[1] for e in events].count("remote_pause_cleared") == 1
    control.request_pause(s, by="dash")                      # a second pause is a new transition
    p.poll_once()
    assert [e[1] for e in events].count("remote_pause_requested") == 2


def test_pause_already_present_at_startup_raises_the_event(kill_switch):
    s = FakeStore()
    control.request_pause(s, by="dash")
    p, events = _poller(s, kill_switch)
    p.poll_once()
    assert p.remote_paused and [e[1] for e in events] == ["remote_pause_requested"]


def test_unreachable_alert_after_silence_once_per_cooldown(kill_switch):
    s = FakeStore()
    clock = Clock()
    p, events = _poller(s, kill_switch, clock=clock, alert_after=300)
    p.poll_once()                                            # ok at t=1000
    s.down = True
    clock.t = 1100
    p.poll_once()
    clock.t = 1299
    p.poll_once()
    assert events == []                                      # < 300 s of silence
    clock.t = 1300
    p.poll_once()
    assert [e[:2] for e in events] == [("ERROR", "control_unreachable")]
    clock.t = 1400
    p.poll_once()
    assert len(events) == 1                                  # cooldown: not every poll
    clock.t = 1300 + control.ControlPoller.ALERT_COOLDOWN_SECONDS
    p.poll_once()
    assert [e[1] for e in events] == ["control_unreachable"] * 2
    s.down = False
    p.poll_once()
    assert events[-1][1] == "control_recovered"


def test_unreachable_alert_counts_from_construction_if_never_readable(kill_switch):
    s = FakeStore()
    s.down = True
    clock = Clock(0)
    p, events = _poller(s, kill_switch, clock=clock, alert_after=300)
    clock.t = 299
    p.poll_once()
    assert events == []
    clock.t = 301
    p.poll_once()
    assert [e[1] for e in events] == ["control_unreachable"]


def test_on_event_exception_does_not_break_polling(kill_switch):
    s = FakeStore()
    control.request_pause(s, by="dash")
    p = control.ControlPoller(s, kill_switch, on_event=lambda *a: 1 / 0)
    p.poll_once()
    assert p.remote_paused is True


# ---------------------------------------------------------------- thread lifecycle

def _poller_threads():
    return [t for t in threading.enumerate() if t.name == "control-poller"]


def test_start_stop_clean_and_idempotent(kill_switch):
    assert _poller_threads() == []
    s = FakeStore()
    control.request_pause(s, by="dash")
    p = control.ControlPoller(s, kill_switch, interval=3600)
    p.stop()                                                 # stop before start is fine
    p.start()
    p.start()                                                # second start does not add a thread
    assert len(_poller_threads()) == 1
    deadline = threading.Event()
    for _ in range(200):                                     # the immediate first poll is async
        if p.remote_paused:
            break
        deadline.wait(0.01)
    assert p.remote_paused is True
    p.stop()
    p.stop()
    assert _poller_threads() == []
    p.start()                                                # restartable
    assert len(_poller_threads()) == 1
    p.stop()
    assert _poller_threads() == []


# ---------------------------------------------------------------- resume is admin-only / CLI

def test_no_frontend_callable_can_resume_except_the_admin_helpers():
    public = {n for n, o in vars(control).items()
              if inspect.isfunction(o) and not n.startswith("_") and o.__module__ == control.__name__}
    resume_like = {n for n in public if any(w in n for w in ("resume", "clear", "unpause", "delete", "remove"))}
    assert resume_like == {"clear_pause", "clear_ack"}
    assert "ADMIN ONLY" in control.clear_pause.__doc__ and "ADMIN ONLY" in control.clear_ack.__doc__
    assert "ONLY call a frontend may make" in control.request_pause.__doc__
