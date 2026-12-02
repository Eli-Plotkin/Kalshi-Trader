"""Remote pause: the bot side (killswitch.kill_switch_active, the poller wiring and the admin CLI).

Everything uses an in-memory fake store and an injected clock: no network, no sleeping."""

from __future__ import annotations

import io
import json
import os

import pytest

from nba_trading import control as admin
from nba_trading import cycle, killswitch, state
from nba_trading.replication import store as replicate
from nba_trading.tests.fakes import use_kill_switch, use_settings
from nba_trading.tests.test_main import FakeClient, FakeScheduler, env  # noqa: F401  (fixtures)
from trader.ledger.control import ACK_KEY, ControlPoller, KEY, read_pause, request_pause
from trader.ledger.tests.test_control import FakeStore, _poller_threads
from trader.ledger.write import Ledger


@pytest.fixture(autouse=True)
def _latch_in_tmp(tmp_path, monkeypatch):
    """The poller now WRITES the local kill-switch file: never let a test touch the repo's STOP_TRADING."""
    use_kill_switch(monkeypatch, str(tmp_path / "STOP_TRADING"))
    monkeypatch.setattr(state, "CONTROL_POLLER", None)
    monkeypatch.setattr(state, "CONTROL_BUILD_FAILED", False)
    monkeypatch.setattr(state, "DRY_RUN", True)


# ---------------------------------------------------------------- kill_switch_active

class FakePoller:
    def __init__(self, paused):
        self.remote_paused = paused


@pytest.mark.parametrize("local,remote,expected", [
    (False, False, False), (True, False, True), (False, True, True), (True, True, True),
])
def test_kill_switch_active_combinations(tmp_path, monkeypatch, local, remote, expected):
    f = tmp_path / "STOP_TRADING"
    use_kill_switch(monkeypatch, str(f))
    if local:
        f.write_text("")
    monkeypatch.setattr(state, "CONTROL_POLLER", FakePoller(remote))
    assert killswitch.kill_switch_active() is expected


def test_kill_switch_active_without_a_poller(tmp_path, monkeypatch):
    f = tmp_path / "STOP_TRADING"
    use_kill_switch(monkeypatch, str(f))
    monkeypatch.setattr(state, "CONTROL_POLLER", None)
    assert killswitch.kill_switch_active() is False
    f.write_text("")
    assert killswitch.kill_switch_active() is True


# ---------------------------------------------------------------- pre_game_job under a remote pause

def test_remote_pause_blocks_order_and_is_final_in_live_mode(env, monkeypatch):  # noqa: F811
    led = Ledger(":memory:")
    monkeypatch.setattr(state, "LEDGER", led)
    monkeypatch.setattr(state, "CONTROL_POLLER", FakePoller(True))
    client = FakeClient()
    cycle.pre_game_job(client, env["portfolio"], env["high_water"], env["scheduler"],
                      env["game"], dry_run=False)
    assert client.order_calls == []
    assert env["scheduler"].jobs == []                       # no retry, no fill check
    assert env["fired"] == [env["game"]["game_id"]]          # final: marked fired
    rows = list(led.conn.execute("SELECT action, reason FROM decisions"))
    assert [(r["action"], r["reason"]) for r in rows] == [("skip", "kill_switch")]


def test_remote_pause_in_dry_run_records_skip_and_does_not_mark_fired(env, monkeypatch):  # noqa: F811
    led = Ledger(":memory:")
    monkeypatch.setattr(state, "LEDGER", led)
    monkeypatch.setattr(state, "CONTROL_POLLER", FakePoller(True))
    client = FakeClient()
    cycle.pre_game_job(client, env["portfolio"], env["high_water"], env["scheduler"],
                      env["game"], dry_run=True)
    assert client.order_calls == [] and env["scheduler"].jobs == [] and env["fired"] == []
    assert led.conn.execute("SELECT reason FROM decisions").fetchone()["reason"] == "kill_switch"


def test_not_paused_still_trades(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(state, "CONTROL_POLLER", FakePoller(False))
    client = FakeClient()
    cycle.pre_game_job(client, env["portfolio"], env["high_water"], env["scheduler"],
                      env["game"], dry_run=False)
    assert len(client.order_calls) == 1


# ---------------------------------------------------------------- bot wiring

def test_start_control_poller_is_noop_without_a_store(monkeypatch):
    monkeypatch.setattr(state, "CONTROL_POLLER", None)
    monkeypatch.setattr(replicate, "build_store", lambda: None)
    killswitch.start_control_poller()
    assert state.CONTROL_POLLER is None and _poller_threads() == []


def test_start_control_poller_failure_is_an_error_event_not_a_crash(monkeypatch):
    led = Ledger(":memory:")
    monkeypatch.setattr(state, "LEDGER", led)
    monkeypatch.setattr(state, "CONTROL_POLLER", None)

    def boom():
        raise RuntimeError("bad credentials")
    monkeypatch.setattr(replicate, "build_store", boom)
    killswitch.start_control_poller()                             # must not raise
    assert state.CONTROL_POLLER is None
    ev = led.conn.execute("SELECT level, kind FROM events").fetchall()
    assert [(e["level"], e["kind"]) for e in ev] == [("ERROR", "control_unavailable")]


def test_start_and_stop_control_poller_with_a_store(monkeypatch):
    s = FakeStore()
    request_pause(s, by="dash")
    monkeypatch.setattr(state, "CONTROL_POLLER", None)
    monkeypatch.setattr(replicate, "build_store", lambda: s)
    use_settings(monkeypatch, CONTROL_POLL_SECONDS=3600)
    killswitch.start_control_poller()
    assert isinstance(state.CONTROL_POLLER, ControlPoller) and len(_poller_threads()) == 1
    killswitch.stop_control_poller()
    assert state.CONTROL_POLLER is None and _poller_threads() == []


def test_config_defaults():
    assert state.SETTINGS.CONTROL_POLL_SECONDS == 30 and state.SETTINGS.CONTROL_ALERT_AFTER_SECONDS == 300


def test_frontend_credential_cannot_resume_the_bot_end_to_end():
    """The owner pauses; an attacker holding the frontend credential writes paused:false, deletes the
    key and corrupts it. The bot stays paused through all of it (the latch)."""
    s = FakeStore()
    p = ControlPoller(s, state.SETTINGS.KILL_SWITCH_FILE, interval=999)
    state.CONTROL_POLLER = p
    request_pause(s, by="dashboard", reason="owner sees a problem")
    p.poll_once()
    assert p.remote_paused and killswitch.kill_switch_active()
    s.data[KEY] = json.dumps({"paused": False}).encode()
    p.poll_once()
    assert killswitch.kill_switch_active() and os.path.exists(state.SETTINGS.KILL_SWITCH_FILE)
    s.data.pop(KEY)
    p.poll_once()
    assert killswitch.kill_switch_active()
    s.data[KEY] = b"{garbage"
    p.poll_once()
    assert killswitch.kill_switch_active()
    s.data[KEY] = b'{"paused": false, "pad": "' + b"A" * 100_000 + b'"}'
    p.poll_once()
    assert killswitch.kill_switch_active() and "too large" in p.last_error
    # and a fresh process (restart) is still paused with the bucket empty or down
    p2 = ControlPoller(FakeStore(), state.SETTINGS.KILL_SWITCH_FILE, interval=999)
    state.CONTROL_POLLER = p2
    p2.poll_once()
    assert killswitch.kill_switch_active()


def _cli(argv, store, monkeypatch):
    monkeypatch.setattr(replicate, "build_store", lambda: store)
    out = io.StringIO()
    rc = admin.main(argv, out=out)
    return rc, out.getvalue()


def test_cli_pause_status_resume(tmp_path, monkeypatch):
    f = tmp_path / "STOP_TRADING"
    use_kill_switch(monkeypatch, str(f))
    s = FakeStore()
    rc, out = _cli(["status"], s, monkeypatch)
    assert rc == 0 and "absent" in out and "not paused" in out
    rc, _ = _cli(["pause", "--reason", "manual"], s, monkeypatch)
    assert rc == 0 and f.exists() and read_pause(s)["reason"] == "manual"
    rc, out = _cli(["status"], s, monkeypatch)
    assert "PRESENT" in out and "PAUSED" in out
    rc, _ = _cli(["resume"], s, monkeypatch)
    assert rc == 0 and not f.exists() and read_pause(s) is None
    assert f.exists() is False and ACK_KEY not in s.data


def test_cli_without_a_store_works_on_the_local_file_and_says_so(tmp_path, monkeypatch):
    f = tmp_path / "STOP_TRADING"
    use_kill_switch(monkeypatch, str(f))
    rc, out = _cli(["pause"], None, monkeypatch)
    assert rc == 0 and f.exists() and "local file only" in out
    rc, out = _cli(["status"], None, monkeypatch)
    assert "not configured" in out
    rc, out = _cli(["resume"], None, monkeypatch)
    assert rc == 0 and not f.exists()


def test_cli_resume_reports_failure_when_remote_clear_fails(tmp_path, monkeypatch):
    f = tmp_path / "STOP_TRADING"
    use_kill_switch(monkeypatch, str(f))
    s = FakeStore()
    request_pause(s, by="dash")
    s.down = True
    f.write_text("latched")
    rc, out = _cli(["resume"], s, monkeypatch)
    assert rc == 1 and "NOT cleared" in out and f.exists()   # remote clear failed: local latch stays


def test_cli_pause_with_unbuildable_store_still_pauses_locally(tmp_path, monkeypatch):
    f = tmp_path / "STOP_TRADING"
    use_kill_switch(monkeypatch, str(f))

    def boom():
        raise RuntimeError("no creds")
    monkeypatch.setattr(replicate, "build_store", boom)
    out = io.StringIO()
    assert admin.main(["pause"], out=out) == 1 and f.exists()


def test_cli_resume_with_unbuildable_store_touches_nothing(tmp_path, monkeypatch):
    f = tmp_path / "STOP_TRADING"
    f.write_text("")
    use_kill_switch(monkeypatch, str(f))

    def boom():
        raise RuntimeError("no creds")
    monkeypatch.setattr(replicate, "build_store", boom)
    assert admin.main(["resume"], out=io.StringIO()) == 2 and f.exists()


def test_build_store_is_none_when_unconfigured(monkeypatch):
    monkeypatch.delenv("REPLICATION_BUCKET", raising=False)
    monkeypatch.delenv("REPLICATION_LOCAL_DIR", raising=False)
    assert replicate.build_store() is None
