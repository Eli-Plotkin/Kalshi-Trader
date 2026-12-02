"""The dashboard reading ledgers written by the engine's writer (trader.ledger.write), and the remote
app end to end. The dashboard package may not import the writer (rule A7), so these live here; the
remote-mode fixtures and helpers come from trader.dashboard.tests.test_remote."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trader.dashboard import auth, data, remote
from trader.dashboard.tests.test_remote import (  # noqa: F401 - env and fake_clock are fixtures
    BOT_MODULES, ENGINE_MODULES, PASSWORD, ROOT, _iso, _login, _run, _shows_data, _text, env, fake_clock)
from trader.ledger.read import connect_ro
from trader.ledger.write import Ledger


def _seed(path, wins=3, losses=1, hb_minutes_ago=5):
    led = Ledger(str(path))
    for i in range(wins + losses):
        d = led.record_decision(game_id=f"g{i}", action="buy", reason="in_band", dry_run=False,
                                home="BOS", away="LAL", ticker=f"T{i}", ask_cents=93, shares=10,
                                limit_price=93, balance_cents=100_000, equity_cents=100_000,
                                band_min=50, band_max=99, fraction=0.05)
        o = led.record_order(decision_id=d, ticker=f"T{i}", client_order_id=f"c{i}",
                             order_id=f"o{i}", count=10, limit_price=93, outcome="placed")
        led.set_filled(f"o{i}", 10)
        led.record_settlement(o, "yes" if i < wins else "no", 10, 93)
    led.record_decision(game_id="gx", action="skip", reason="outside_band:80", dry_run=False,
                        home="A", away="B", band_min=50, band_max=99, fraction=0.05)
    led.record_order(decision_id=None, ticker="TX", client_order_id="cx", order_id=None,
                     count=5, limit_price=93, outcome="insufficient_funds")
    led.record_snapshot(90_000, 9_300, 99_300, 100_000, 0.7)
    led.record_event("INFO", "heartbeat", "ok")
    led.conn.execute("UPDATE events SET ts=?", ((datetime.now(timezone.utc)
                      - timedelta(minutes=hb_minutes_ago)).isoformat(),))
    led.conn.commit()
    led.close()


@pytest.fixture()
def seeded(tmp_path):
    p = tmp_path / "l.sqlite"
    _seed(p)
    return p


def test_connection_is_read_only(seeded):
    conn = connect_ro(str(seeded))
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM decisions")


def test_trades_and_metrics(seeded):
    f = data.load_frames(connect_ro(str(seeded)))
    t = f["trades"]
    assert sorted(t["status"]) == ["insufficient_funds", "settled", "settled", "settled", "settled"]
    m = data.trade_metrics(t)
    assert (m["settled"], m["wins"], m["losses"]) == (4, 3, 1)
    assert m["win_rate"] == 0.75
    # 3 wins * 10 * 7c - fees, 1 loss * 10 * 93c
    assert m["net_pnl_cents"] < 3 * 70 - 930 + 1
    assert m["roi"] == pytest.approx(m["net_pnl_cents"] / (4 * 930))


def test_open_and_unfilled_statuses(tmp_path):
    led = Ledger(str(tmp_path / "l.sqlite"))
    d = led.record_decision(game_id="g", action="buy", reason="r", dry_run=False)
    led.record_order(decision_id=d, ticker="A", client_order_id="a", order_id="oa", count=5,
                     limit_price=92, outcome="placed")                      # no settlement yet
    o2 = led.record_order(decision_id=d, ticker="B", client_order_id="b", order_id="ob", count=5,
                          limit_price=92, outcome="placed")
    led.set_filled("ob", 0)
    led.record_settlement(o2, "no", 0, 92)                                  # never filled
    led.close()
    t = data.load_frames(connect_ro(str(tmp_path / "l.sqlite")))["trades"]
    assert sorted(t["status"]) == ["open", "unfilled"]
    assert data.trade_metrics(t)["settled"] == 0 and data.trade_metrics(t)["open"] == 1


def test_implied_edge_numbers(seeded):
    # seeded: 3 wins, 1 loss, all bought at 93c
    t = data.load_frames(connect_ro(str(seeded)))["trades"]
    e = data.implied_edge(t)
    assert (e["n"], e["wins"], e["losses"]) == (4, 3, 1)
    assert e["win_rate"] == 0.75 and e["implied_rate"] == pytest.approx(0.93)
    assert e["edge_pts"] == pytest.approx(-18.0)
    assert e["expected_wins"] == pytest.approx(3.72)
    # P(>=3 wins of 4 at p=.93) = 4*.93^3*.07 + .93^4
    assert e["p_value"] == pytest.approx(4 * 0.93**3 * 0.07 + 0.93**4)
    assert e["wilson_lo"] < 0.75 < e["wilson_hi"]


def test_implied_edge_significant_for_long_perfect_record(tmp_path):
    led = Ledger(str(tmp_path / "l.sqlite"))
    for i in range(70):
        d = led.record_decision(game_id=f"g{i}", action="buy", reason="r", dry_run=False)
        o = led.record_order(decision_id=d, ticker=f"T{i}", client_order_id=f"c{i}",
                             order_id=f"o{i}", count=10, limit_price=93, outcome="placed")
        led.set_filled(f"o{i}", 10)
        led.record_settlement(o, "yes", 10, 93)
    led.close()
    e = data.implied_edge(data.load_frames(connect_ro(str(tmp_path / "l.sqlite")))["trades"])
    assert e["p_value"] == pytest.approx(0.93**70)           # ~0.006
    assert e["edge_pts"] == pytest.approx(7.0)


def test_implied_edge_none_without_settled_trades(tmp_path):
    Ledger(str(tmp_path / "l.sqlite")).close()
    t = data.load_frames(connect_ro(str(tmp_path / "l.sqlite")))["trades"]
    assert data.implied_edge(t) is None and data.pnl_vs_pricing(t).empty


def test_pnl_vs_pricing_baseline_is_negative_fees(seeded):
    t = data.load_frames(connect_ro(str(seeded)))["trades"]
    c = data.pnl_vs_pricing(t)
    assert len(c) == 4 and (c["implied_baseline"].diff().dropna() < 0).all()
    assert c["actual"].iloc[-1] == pytest.approx(t[t.status == "settled"]["pnl_cents"].sum() / 100)


def test_heartbeat_age_and_skip_reasons(seeded):
    f = data.load_frames(connect_ro(str(seeded)))
    assert 4 < data.heartbeat_age_minutes(f["events"]) < 7
    r = data.skip_reason_counts(f["decisions"])
    assert list(r["reason"]) == ["outside_band"]                    # ':80' detail stripped


def test_empty_ledger_is_handled(tmp_path):
    Ledger(str(tmp_path / "l.sqlite")).close()
    f = data.load_frames(connect_ro(str(tmp_path / "l.sqlite")))
    assert data.trade_metrics(f["trades"])["settled"] == 0
    assert data.heartbeat_age_minutes(f["events"]) is None
    assert f["paper"].empty


def test_app_renders_with_data_and_when_empty(seeded, tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    path = str(Path(data.__file__).with_name("app.py"))

    monkeypatch.setenv("LEDGER_FILE", str(seeded))
    at = AppTest.from_file(path, default_timeout=30).run()
    assert not at.exception, at.exception
    assert len(at.tabs) == 5

    # no sidebar anymore, and the kill-switch toggle is present
    assert len(at.sidebar.children) == 0
    assert [t.label for t in at.toggle] == ["Pause trading (kill switch)"]

    monkeypatch.setenv("LEDGER_FILE", str(tmp_path / "missing.sqlite"))
    at = AppTest.from_file(path, default_timeout=30).run()
    assert not at.exception and any("No ledger yet" in w.value for w in at.warning)


def test_kill_toggle_writes_and_clears_the_real_file(seeded, tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    kill = tmp_path / "STOP_TRADING"
    monkeypatch.setenv("KILL_SWITCH_FILE", str(kill))
    monkeypatch.setenv("LEDGER_FILE", str(seeded))
    path = str(Path(data.__file__).with_name("app.py"))

    at = AppTest.from_file(path, default_timeout=30).run()
    assert not kill.exists()
    at.toggle[0].set_value(True).run()
    assert kill.exists() and not at.exception
    at.toggle[0].set_value(False).run()
    assert not kill.exists()


def _paper_ledger(path, results):
    """results: list of ('yes'|'no') for in-band dry-run games, all asked at 93c."""
    led = Ledger(str(path))
    for i, r in enumerate(results):
        d = led.record_decision(game_id=f"g{i}", action="skip", reason="in_band_unfunded", dry_run=True,
                                ticker=f"T{i}", ask_cents=93, limit_price=93, balance_cents=9,
                                equity_cents=9, band_min=50, band_max=99, fraction=0.05)
        led.record_paper_trade(d, f"T{i}", 93, r)
    led.close()


def test_paper_trades_feed_the_same_edge_math(tmp_path):
    _paper_ledger(tmp_path / "l.sqlite", ["yes"] * 9 + ["no"])
    f = data.load_frames(connect_ro(str(tmp_path / "l.sqlite")))
    e = data.implied_edge(f["paper"])
    assert (e["n"], e["wins"], e["losses"]) == (10, 9, 1)
    assert e["implied_rate"] == pytest.approx(0.93) and e["edge_pts"] == pytest.approx(-3.0)
    assert not data.pnl_vs_pricing(f["paper"]).empty


def test_dashboard_loads_a_ledger_written_before_paper_trades_existed(tmp_path):
    p = tmp_path / "old.sqlite"
    Ledger(str(p)).close()
    conn = sqlite3.connect(p)
    conn.execute("DROP TABLE paper_trades")
    conn.commit()
    conn.close()
    f = data.load_frames(connect_ro(str(p)))
    assert f["paper"].empty and data.implied_edge(f["paper"]) is None


def test_app_renders_paper_source(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    _paper_ledger(tmp_path / "l.sqlite", ["yes", "yes", "no"])
    monkeypatch.setenv("LEDGER_FILE", str(tmp_path / "l.sqlite"))
    at = AppTest.from_file(str(Path(data.__file__).with_name("app.py")),
                           default_timeout=30).run()
    assert not at.exception, at.exception
    assert any("Paper" in o for o in at.radio[0].options)
    assert at.radio[0].value.startswith("Paper")             # no live trades -> defaults to paper


def test_external_kill_switch_changes_are_never_reverted_by_a_refresh(seeded, tmp_path, monkeypatch):
    """A `touch STOP_TRADING` from a terminal must survive the dashboard's periodic rerun."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    kill = tmp_path / "STOP_TRADING"
    monkeypatch.setenv("KILL_SWITCH_FILE", str(kill))
    monkeypatch.setenv("LEDGER_FILE", str(seeded))
    at = AppTest.from_file(str(Path(data.__file__).with_name("app.py")),
                           default_timeout=30).run()
    assert at.toggle[0].value is False

    kill.write_text("paused from a terminal")        # operator pauses outside the dashboard
    at.run()                                          # what the 30s refresh does
    assert kill.exists()                              # NOT deleted by the stale toggle
    assert at.toggle[0].value is True                 # and the toggle now reflects it

    kill.unlink()                                     # resumed outside the dashboard
    at.run()
    assert not kill.exists() and at.toggle[0].value is False


def _recovered_ledger(path):
    led = Ledger(str(path))
    d = led.record_decision(game_id="g1", action="buy", reason="in_band", dry_run=False,
                            ticker="T1", ask_cents=93, limit_price=93)
    pk, _ = led.begin_order(d, "T1", "c1", 10, 93)
    led.mark_placed(pk, "oid-1")                                       # limit 93c ...
    led.upsert_fills([{"fill_id": "f1", "order_id": "oid-1", "ticker": "T1", "count": 10,
                       "price_cents": 91, "side": "yes", "action": "buy", "fee_cents": 20, "ts": None}])
    led.record_settlement_from_fills(pk, "yes")                        # ... but Kalshi filled at 91c
    a = led.adopt_order("T2", "oid-2", 5, 94, limit_price=94)          # a trade the bot had lost
    led.upsert_fills([{"fill_id": "f2", "order_id": "oid-2", "ticker": "T2", "count": 5,
                       "price_cents": 94, "side": "yes", "action": "buy", "fee_cents": 8, "ts": None}])
    led.record_settlement_from_fills(a, "no")
    led.begin_order(None, "T3", "c3", 5, 92)                           # still unresolved
    led.close()


def test_adopted_trades_count_as_live_trades_and_use_the_price_actually_paid(tmp_path):
    _recovered_ledger(tmp_path / "l.sqlite")
    t = data.load_frames(connect_ro(str(tmp_path / "l.sqlite")))["trades"]
    by = {r["ticker"]: r for r in t.to_dict("records")}
    assert by["T1"]["status"] == "settled" and by["T2"]["status"] == "settled"      # adopted -> a real trade
    assert by["T1"]["limit_price"] == 93 and by["T1"]["entry_cents"] == pytest.approx(91)
    assert by["T1"]["source"] == "kalshi_fills"
    assert by["T3"]["status"] == "submitting"                                       # unresolved is visible
    m = data.trade_metrics(t)
    assert (m["settled"], m["wins"], m["losses"]) == (2, 1, 1)
    assert m["avg_price"] == pytest.approx((91 + 94) / 2)


def test_implied_edge_uses_the_fill_price_not_the_limit(tmp_path):
    _recovered_ledger(tmp_path / "l.sqlite")
    t = data.load_frames(connect_ro(str(tmp_path / "l.sqlite")))["trades"]
    e = data.implied_edge(t)
    assert e["implied_rate"] == pytest.approx((0.91 + 0.94) / 2)       # not (0.93 + 0.94) / 2


def test_connect_ro_turns_trusted_schema_off(seeded):
    """The synced ledger is downloaded from a bucket, so it is untrusted input."""
    conn = connect_ro(str(seeded))
    assert conn.execute("PRAGMA trusted_schema").fetchone()[0] == 0
    # the read-only open and the frames still work with it off
    assert len(data.load_frames(conn)["decisions"]) > 0


def _sync(fk, ledger=True, age=10, hb_minutes=2, alive_seconds=None, **state):
    """Pretend the subscriber has synced: a ledger copy plus sync_state.json. The seq advanced about
    2 s after the snapshot was generated (frontend clock), so the skew-proof age equals `age` - 2 s."""
    fk.data_dir.mkdir(parents=True, exist_ok=True)
    if ledger:
        _seed(fk.data_dir / "ledger.sqlite", hb_minutes_ago=hb_minutes)
    s = {"checked_at": _iso(1), "last_ok_at": _iso(1), "seq": 7, "generated_at": _iso(age),
         "seq_advanced_at": _iso(max(age - 2, 0)),
         "bot_heartbeat_at": _iso(minutes_ago=hb_minutes), "error": None, "consecutive_errors": 0}
    if alive_seconds is not None:
        s["bot_alive_at"] = _iso(age + alive_seconds)
    s.update(state)
    (fk.data_dir / "sync_state.json").write_text(json.dumps(s))


def test_remote_without_a_password_refuses_to_render_data(env, monkeypatch):
    monkeypatch.delenv("DASHBOARD_PASSWORD")
    _sync(env)
    at = _run()
    assert not at.exception
    assert any("DASHBOARD_PASSWORD" in e.value and "refuses" in e.value for e in at.error)
    assert not _shows_data(at) and not at.text_input        # not even a login form
    assert env.started == []                                  # nothing synced or read either


def test_remote_with_a_blank_password_also_refuses(env, monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "   ")
    _sync(env)
    at = _run()
    assert any("DASHBOARD_PASSWORD" in e.value for e in at.error) and not _shows_data(at)


def test_wrong_password_is_denied_and_nothing_is_shown(env):
    _sync(env)
    at = _run()
    assert not _shows_data(at) and env.started == []
    assert [t.label for t in at.text_input] == ["Password"]
    at = _login(at, "not the password")
    assert not at.exception
    assert any("Incorrect password" in e.value for e in at.error)
    assert not _shows_data(at) and env.started == []
    shown = _text(at)
    assert PASSWORD not in shown and "not the password" not in shown
    assert str(env.data_dir) not in shown and "ledger" not in shown.lower()


def test_failed_attempts_are_counted_and_delayed(env, monkeypatch):
    waits = []
    monkeypatch.setattr(auth, "_sleep", waits.append)
    _sync(env)
    at = _run()
    at = _login(at, "bad1")
    at = _login(at, "bad2")
    assert any("2 failed attempts" in e.value for e in at.error)
    assert len(waits) == 2 and waits[1] > waits[0] > 0
    assert auth.failure_delay(1) < auth.failure_delay(5) <= auth.MAX_DELAY_SECONDS
    assert auth.failure_delay(10_000) == auth.MAX_DELAY_SECONDS


def test_right_password_shows_the_dashboard(env):
    _sync(env)
    at = _login(_run())
    assert not at.exception, at.exception
    assert len(at.tabs) == 5
    assert at.session_state[auth.AUTH_KEY] is True
    # the form's widget value is cleared on submit and the password is never stored by the app
    assert all(PASSWORD not in str(at.session_state[k]) for k in at.session_state.keys()
               if k != "dashboard_login_password")


def test_password_is_compared_with_hmac_compare_digest(env, monkeypatch):
    calls = []
    real = auth.hmac.compare_digest
    monkeypatch.setattr(auth.hmac, "compare_digest", lambda a, b: calls.append((a, b)) or real(a, b))
    _sync(env)
    _login(_run())
    assert calls and all(isinstance(a, bytes) and isinstance(b, bytes) for a, b in calls)
    src = Path(auth.__file__).read_text()
    assert "hmac.compare_digest" in src and "==" not in re.sub(r'"[^"\n]*"|#.*', "", src).replace("!=", "")


def test_logout_returns_to_the_login_form(env):
    _sync(env)
    at = _login(_run())
    assert len(at.tabs) == 5
    logout = [b for b in at.button if b.label == "Log out"]
    assert len(logout) == 1
    logout[0].click()
    at.run()
    assert not _shows_data(at) and [t.label for t in at.text_input] == ["Password"]
    assert not at.session_state[auth.AUTH_KEY] if auth.AUTH_KEY in at.session_state else True


def test_local_mode_has_no_gate_unless_a_password_is_set(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHBOARD_MODE", raising=False)
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    p = tmp_path / "l.sqlite"
    _seed(p)
    monkeypatch.setenv("LEDGER_FILE", str(p))
    at = _run()
    assert len(at.tabs) == 5 and not [b for b in at.button if b.label == "Log out"]

    monkeypatch.setenv("DASHBOARD_PASSWORD", PASSWORD)
    monkeypatch.setattr(auth, "_sleep", lambda s: None)
    at = _run()
    assert not _shows_data(at) and [t.label for t in at.text_input] == ["Password"]
    at = _login(at)
    assert len(at.tabs) == 5


def test_invalid_mode_is_an_error_not_silently_local(monkeypatch, tmp_path):
    p = tmp_path / "l.sqlite"
    _seed(p)
    monkeypatch.setenv("LEDGER_FILE", str(p))
    monkeypatch.setenv("DASHBOARD_MODE", "remtoe")
    at = _run()
    assert any("DASHBOARD_MODE" in e.value for e in at.error) and not _shows_data(at)


def test_remote_renders_from_the_synced_ledger_and_starts_the_sync_once(env):
    _sync(env, age=12)
    at = _login(_run())
    assert not at.exception, at.exception
    assert len(at.tabs) == 5
    assert env.started == [(env.store, str(env.data_dir), 30)]
    assert any(re.match(r"Data as of \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC \(\d+ s ago\)", s.value)
               for s in at.success)
    assert any(re.fullmatch(r"Bot heartbeat [12] min ago", c.value) for c in at.caption)   # 2 min - 2 s skew-proof
    at.run()                                                  # a rerun must not start another thread
    assert len(env.started) == 1
    assert str(env.data_dir) not in _text(at)                 # no ledger path in remote mode
    assert [m.value for m in at.metric if m.label == "Drawdown"] == ["0.7%"]
    assert not [m for m in at.metric if m.delta and "limit" in str(m.delta)]   # no local-config limits


def test_banner_is_above_the_title_and_amber_red_by_age(env):
    _sync(env, age=150)
    at = _login(_run())
    assert any("lagging" in w.value for w in at.warning) and not at.success
    _sync(env, age=900)
    at.run()
    assert any("STALE" in e.value for e in at.error)


def test_fresh_snapshot_with_a_silent_bot_says_so(env):
    _sync(env, age=5, hb_minutes=60)
    at = _login(_run())
    assert any("replication OK, bot silent" in w.value for w in at.warning)
    assert any(s.value.startswith("Data as of") for s in at.success)       # banner itself is green


def test_waiting_for_first_data_is_a_clear_state_not_a_crash(env):
    at = _login(_run())                                       # nothing synced yet: no ledger, no state
    assert not at.exception, at.exception
    assert any("Waiting for the first data" in i.value for i in at.info)
    assert len(at.tabs) == 0
    assert env.started                                        # but the sync thread was started
    _sync(env)                                                # the first sync lands
    at.run()
    assert len(at.tabs) == 5 and not at.exception


def test_sync_error_is_shown_with_time_since_last_good_sync(env):
    _sync(env, age=100, error="EndpointConnectionError: could not reach bucket", consecutive_errors=4,
          last_ok_at=_iso(seconds_ago=95))
    at = _login(_run())
    msg = " ".join(w.value for w in at.warning)
    assert "EndpointConnectionError" in msg and "4 failures in a row" in msg
    assert re.search(r"Last good sync \d+ s ago", msg)
    assert len(at.tabs) == 5                                  # still serves the last good data


def test_request_pause_calls_control_with_the_store_and_there_is_no_resume_control(env, tmp_path):
    _sync(env)
    at = _login(_run())
    assert not at.toggle                                       # the local kill-switch toggle is gone
    assert [b.label for b in at.button if b.label != "Log out"] == ["Request pause"]
    assert not any("resume" in (b.label or "").lower() for b in at.button)
    assert any("python -m trader.engine.admin resume" in i.value for i in at.info)

    next(t for t in at.text_input if t.label.startswith("Reason")).set_value("injury news")
    next(b for b in at.button if b.label == "Request pause").click()
    at.run()
    assert not at.exception, at.exception
    assert env.pause_calls == [(env.control_store, "dashboard", "injury news")]
    assert any("Pause requested" in s.value for s in at.success)
    assert env.cleared == []                                   # resume/clear is never reachable
    assert not (tmp_path / "STOP_TRADING").exists()


def test_failed_pause_request_is_shown_as_an_error(env):
    _sync(env)
    env.request_error = OSError("AccessDenied")
    at = _login(_run())
    next(b for b in at.button if b.label == "Request pause").click()
    at.run()
    assert any("Could not request the pause" in e.value and "AccessDenied" in e.value for e in at.error)
    assert not [s for s in at.success if "Pause requested" in s.value]


def test_current_remote_pause_state_is_shown(env):
    _sync(env)
    env.pause_state = {"paused": True, "requested_at": "2026-10-29T18:00:00+00:00",
                       "by": "dashboard", "reason": "injury news"}
    at = _login(_run())
    assert ("Remote pause", "REQUESTED") in [(m.label, m.value) for m in at.metric]
    assert any("injury news" in t.value for t in at.text)            # plain text, not markdown
    assert not any("injury news" in w.value for w in at.warning)

    env.pause_state = None
    at.run()
    assert ("Remote pause", "not requested") in [(m.label, m.value) for m in at.metric]


def test_unreadable_pause_state_degrades_to_unknown(env):
    _sync(env)
    env.pause_state = ConnectionError("bucket unreachable")
    at = _login(_run())
    assert not at.exception, at.exception
    assert ("Remote pause", "unknown") in [(m.label, m.value) for m in at.metric]
    assert len(at.tabs) == 5


@pytest.mark.skipif(not (ROOT / "src/trader/ledger/replication/subscriber.py").exists()
                    or not (ROOT / "src/trader/engine/admin.py").exists(),
                    reason="replication/control modules not present yet")
def test_real_replication_and_control_modules_import_without_trading_dependencies(tmp_path):
    bot = sorted(set(BOT_MODULES) - {"trader.engine.admin"})          # admin is the module under test
    script = ("import sys\n"
              "import trader.ledger.replication.subscriber, trader.engine.replicate, trader.engine.admin\n"
              "bad = sorted(m for m in sys.modules if m.split('.')[0] in ('kalshi','agent_trader','apscheduler')"
              f" or m.split('.')[:2] == ['trader','kalshi'] or m in {bot!r})\n"
              "assert not bad, bad\nprint('OK')\n")
    env = {k: v for k, v in os.environ.items() if k not in ("API_KEY_ID", "PRIVATE_KEY_PATH")}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), str(ROOT)])
    out = subprocess.run([sys.executable, "-c", script], env=env, cwd=str(tmp_path),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and "OK" in out.stdout, out.stdout + out.stderr


def _fragment_rerun(at):
    """What a browser's auto-rerun (or a crafted BackMsg) does: re-run the REGISTERED fragments only,
    without going through the script top (and therefore without the gate)."""
    import streamlit.testing.v1.local_script_runner as lsr
    ids = list(at._fragment_storage._fragments)
    orig = lsr.RerunData
    lsr.RerunData = lambda **kw: orig(fragment_id_queue=ids, is_fragment_scoped_rerun=True, **kw)
    try:
        at.run()
    finally:
        lsr.RerunData = orig
    return ids


def test_reviewer_r10_logged_out_fragment_rerun_renders_nothing_and_starts_nothing(env, monkeypatch):
    _sync(env)
    at = _login(_run())
    assert len(at.tabs) == 5 and len(env.started) == 1
    at.button(key="dashboard_logout").click()
    at.run()
    assert not _shows_data(at) and [t.label for t in at.text_input] == ["Password"]

    calls = []
    for name in ("ensure_sync_started", "load_sync_state", "current_pause", "current_ack"):
        real = getattr(remote, name)
        monkeypatch.setattr(remote, name, lambda *a, _n=name, _r=real, **k: calls.append(_n) or _r(*a, **k))
    env.started.clear()

    ids = _fragment_rerun(at)
    assert ids, "the fragments are still registered after logout: that is why each must check itself"
    assert not at.exception, at.exception
    assert calls == [] and env.started == []                    # nothing read, nothing started
    assert not at.success and not at.caption and not at.info and not at.tabs and not at.metric
    assert not at.dataframe and not at.warning
    assert auth.AUTH_KEY not in at.session_state


def test_logout_clears_the_session_state_completely(env):
    _sync(env)
    at = _login(_run())
    next(t for t in at.text_input if t.label.startswith("Reason")).set_value("my private note")
    next(b for b in at.button if b.label == "Request pause").click()
    at.run()
    assert "pause_result" in at.session_state
    at.button(key="dashboard_logout").click()
    at.run()
    keys = set(at.session_state.keys())
    assert not (keys & {auth.AUTH_KEY, "pause_result", "pause_reason", "pause_request"}), keys
    assert "my private note" not in " ".join(str(at.session_state[k]) for k in keys)
    assert not _shows_data(at)


def test_fragment_rerun_works_normally_while_logged_in(env):
    _sync(env)
    at = _login(_run())
    _fragment_rerun(at)
    assert not at.exception and len(at.tabs) == 5


def test_once_the_budget_is_used_up_even_the_right_password_is_rejected_with_the_generic_message(env, fake_clock):
    _sync(env)
    for _ in range(auth.LOGIN_BUDGET):                           # failures by OTHER sessions
        assert auth._reserve_attempt() is not None
    at = _login(_run(), PASSWORD)
    assert not at.exception
    assert auth.AUTH_KEY not in at.session_state and not _shows_data(at) and env.started == []
    msg = " ".join(e.value for e in at.error)
    assert msg.startswith(auth.FAILURE_MESSAGE)
    assert "budget" not in msg.lower() and "locked" not in msg.lower() and "too many" not in msg.lower()
    # identical wording to an ordinary wrong password (nothing about the budget leaks)
    fake_clock[0] += auth.LOGIN_WINDOW_SECONDS + 1
    auth._recent_failures.clear()
    at2 = _login(_run(), "wrong")
    assert " ".join(e.value for e in at2.error) == msg

    fake_clock[0] += 1
    at3 = _login(_run(), PASSWORD)                               # budget free again: the right password works
    assert len(at3.tabs) == 5


def test_failures_in_separate_sessions_share_one_budget(env, fake_clock):
    _sync(env)
    for _ in range(3):
        _login(_run(), "nope")                                   # three different browser sessions
    assert auth.recent_failure_count() == 3
    at = _login(_run(), PASSWORD)
    assert len(at.tabs) == 5                                     # a right answer is not charged
    assert auth.recent_failure_count() == 3


def test_the_per_session_delay_still_applies(env, monkeypatch):
    waits = []
    monkeypatch.setattr(auth, "_sleep", waits.append)
    _sync(env)
    at = _run()
    _login(at, "a")
    _login(at, "b")
    assert len(waits) == 2 and waits[1] > waits[0] > 0


def test_password_is_never_logged_printed_or_displayed(env, caplog, capsys):
    import logging
    caplog.set_level(logging.DEBUG)
    _sync(env)
    guess = "hunter2-very-secret-guess"
    at = _login(_run(), guess)
    at = _login(at, PASSWORD)
    out = capsys.readouterr()
    assert guess not in caplog.text and PASSWORD not in caplog.text
    assert guess not in out.out + out.err and PASSWORD not in out.out + out.err
    assert guess not in _text(at) and PASSWORD not in _text(at)
    src = Path(auth.__file__).read_text()
    assert not re.search(r"\b(print|logging|logger|log)\b\s*[.(]", re.sub(r'"""[\s\S]*?"""|#.*', "", src))


HOSTILE = "[click me](http://evil.example) **bold** <script>alert(1)</script> ![x](http://evil/x.png) $$ `code`"


def test_pause_by_and_reason_are_plain_text_never_markdown(env):
    _sync(env)
    env.pause_state = {"paused": True, "requested_at": _iso(5), "by": HOSTILE, "reason": HOSTILE + "\nline2"}
    at = _login(_run())
    assert not at.exception
    texts = [t.value for t in at.text]
    assert any("[click me](http://evil.example)" in t for t in texts)         # shown literally, via st.text
    for coll in (at.markdown, at.warning, at.error, at.info, at.success, at.caption):
        for e in coll:
            assert "evil" not in e.value and "<script>" not in e.value, (type(e).__name__, e.value)
    assert not any("\n" in t for t in texts)                                  # one line


def test_pause_fields_are_truncated(env):
    _sync(env)
    env.pause_state = {"paused": True, "requested_at": _iso(5), "by": "b" * 5000, "reason": "r" * 5000}
    at = _login(_run())
    shown = " ".join(t.value for t in at.text)
    assert "b" * (remote.MAX_BY_CHARS + 1) not in shown and "r" * (remote.MAX_REASON_CHARS + 1) not in shown
    assert "b" * (remote.MAX_BY_CHARS - 5) in shown and "r" * (remote.MAX_REASON_CHARS - 5) in shown


def test_pause_request_and_ack_are_shown_and_acknowledged(env):
    _sync(env)
    req = _iso(20)
    env.pause_state = {"paused": True, "requested_at": req, "by": "dashboard", "reason": "injury"}
    env.ack_state = {"acked_at": _iso(5), "pause_requested_at": req, "latched": True, "by": "bot"}
    at = _login(_run())
    texts = " | ".join(t.value for t in at.text)
    assert f"requested by dashboard at {req}" in texts and "acknowledged by bot at" in texts
    assert not [w for w in at.warning if "not acknowledged" in w.value]


def test_missing_ack_after_two_poll_intervals_warns_but_not_before(env):
    _sync(env)
    env.pause_state = {"paused": True, "requested_at": _iso(10), "by": "dashboard", "reason": ""}
    at = _login(_run())
    assert not [w for w in at.warning if "not acknowledged" in w.value]               # only 10 s old: be patient
    assert any("not yet acknowledged" in t.value for t in at.text)
    assert remote.ACK_WARN_SECONDS == 60
    env.pause_state = {"paused": True, "requested_at": _iso(61), "by": "dashboard", "reason": ""}
    at.run()
    warns = [w.value for w in at.warning if "not acknowledged" in w.value]
    assert warns and "60 s" in warns[0]


def test_latched_pause_with_a_vanished_bucket_flag_is_shown(env):
    _sync(env)
    env.pause_state = None
    env.ack_state = {"acked_at": _iso(100), "pause_requested_at": _iso(200), "latched": True, "by": "bot"}
    at = _login(_run())
    assert any("latched" in w.value for w in at.warning)
    assert ("Remote pause", "LATCHED") in [(m.label, m.value) for m in at.metric]


def test_exceptions_from_read_pause_and_read_ack_degrade_to_unknown_without_crashing(env):
    _sync(env)
    env.pause_state = {"paused": True, "requested_at": _iso(100), "by": "dashboard", "reason": ""}
    env.ack_state = TimeoutError("ack bucket slow " + HOSTILE)
    at = _login(_run())
    assert not at.exception, at.exception
    assert len(at.tabs) == 5
    texts = " | ".join(t.value for t in at.text)
    assert "Bot acknowledgement: unknown" in texts
    assert not any("evil" in e.value for e in list(at.markdown) + list(at.warning) + list(at.error) + list(at.info))
    env.pause_state = ValueError("pause.json is malformed")
    env.ack_state = None
    at.run()
    assert not at.exception and ("Remote pause", "unknown") in [(m.label, m.value) for m in at.metric]


def test_pause_goes_through_the_control_store_not_the_data_store(env):
    _sync(env)
    assert env.control_store is not env.store
    at = _login(_run())
    next(b for b in at.button if b.label == "Request pause").click()
    at.run()
    assert [c[0] is env.control_store for c in env.pause_calls] == [True]


def test_app_shows_bot_alive_and_silent(env):
    _sync(env, age=5, alive_seconds=20)
    at = _login(_run())
    assert any(re.fullmatch(r"Bot alive \d+ s ago", c.value) for c in at.caption)
    assert ("Bot", "alive") in [(m.label, m.value) for m in at.metric]
    _sync(env, age=5, alive_seconds=400)
    at.run()
    assert any("replication OK, bot silent" in w.value for w in at.warning)
    assert ("Bot", "SILENT") in [(m.label, m.value) for m in at.metric]


def test_app_banner_flags_clock_skew_and_is_never_green(env):
    _sync(env, age=5, generated_at=_iso(seconds_ago=-300))       # snapshot stamped 5 min in the future
    at = _login(_run())
    assert any("clock skew between hosts" in w.value for w in at.warning)
    assert not at.success


def test_app_banner_frozen_seq_goes_amber_then_red(env):
    _sync(env, age=5, seq_advanced_at=_iso(90), generated_at=_iso(93))
    at = _login(_run())
    assert any("lagging" in w.value for w in at.warning) and not at.success
    _sync(env, age=5, seq_advanced_at=_iso(300), generated_at=_iso(303))
    at.run()
    assert any("STALE" in e.value for e in at.error)


def test_a_corrupt_synced_ledger_shows_the_retry_message_not_a_traceback(env):
    _sync(env, ledger=False)
    (env.data_dir / "ledger.sqlite").write_bytes(b"this is not a sqlite database" * 100)
    at = _login(_run())
    assert not at.exception, at.exception
    assert any("could not be read yet" in e.value and "Retrying" in e.value for e in at.error)
    assert not _shows_data(at)


def test_a_synced_ledger_with_a_missing_table_shows_the_retry_message(env):
    import sqlite3
    _sync(env, ledger=False)
    conn = sqlite3.connect(env.data_dir / "ledger.sqlite")
    conn.execute("CREATE TABLE unrelated (x)")
    conn.commit()
    conn.close()
    at = _login(_run())
    assert not at.exception, at.exception
    assert any("could not be read yet" in e.value for e in at.error)


def test_remote_app_touches_no_trading_module_even_after_login_and_pause(env, monkeypatch):
    """Block every trading module at import time, then use the whole remote app: log in, render, request a
    pause. If anything in the dashboard path imported or called into them, the run would raise ImportError."""
    for name in ("kalshi", "trader.kalshi", "trader.kalshi.session", "trader.kalshi.convert",
                 "trader.kalshi.read", "trader.kalshi.trade", "trader.engine.preflight", "agent_trader", "apscheduler",
                 "apscheduler.schedulers.background", "nba_trading.executor") + ENGINE_MODULES:
        monkeypatch.setitem(sys.modules, name, None)               # None => `import name` raises ImportError
    _sync(env)
    at = _login(_run())
    assert not at.exception, at.exception
    assert len(at.tabs) == 5
    next(b for b in at.button if b.label == "Request pause").click()
    at.run()
    assert not at.exception, at.exception
    assert env.pause_calls and any("Pause requested" in s.value for s in at.success)


def test_end_to_end_with_the_real_modules_and_two_separate_buckets(tmp_path, monkeypatch):
    """Real publisher -> LocalDirStore data bucket -> real subscriber thread -> dashboard, and the pause
    through a SEPARATE control directory with the real control.read_pause / read_ack."""
    import time
    from trader.engine.replicate import control_store_from_env
    from trader.ledger import control
    from trader.ledger.replication.publisher import publish_once
    from trader.ledger.replication.store import LocalDirStore
    from trader.ledger.write import Ledger

    src = tmp_path / "src.sqlite"
    led = Ledger(str(src))
    led.record_event("INFO", "heartbeat", "ok")
    led.close()
    data_bucket, control_bucket = tmp_path / "databucket", tmp_path / "controlbucket"
    publish_once(LocalDirStore(str(data_bucket)), str(src))

    for k in ("API_KEY_ID", "PRIVATE_KEY_PATH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DASHBOARD_MODE", "remote")
    monkeypatch.setenv("DASHBOARD_PASSWORD", PASSWORD)
    monkeypatch.setenv("DASHBOARD_DATA_DIR", str(tmp_path / "dash"))
    monkeypatch.setenv("DASHBOARD_SYNC_SECONDS", "5")
    monkeypatch.setenv("REPLICATION_LOCAL_DIR", str(data_bucket))
    monkeypatch.setenv("CONTROL_LOCAL_DIR", str(control_bucket))
    monkeypatch.setattr(auth, "_sleep", lambda s: None)
    auth._recent_failures.clear()
    remote._store.clear(); remote._control_store.clear(); remote._start_subscriber.clear()
    try:
        at = _login(_run())
        deadline = time.time() + 20
        while time.time() < deadline and not at.tabs:
            time.sleep(0.3)
            at.run()
        assert not at.exception, at.exception
        assert len(at.tabs) == 5, "the real subscriber never delivered the ledger"
        assert any(s.value.startswith("Data as of ") for s in at.success), [w.value for w in at.warning]

        next(t for t in at.text_input if t.label.startswith("Reason")).set_value("e2e")
        next(b for b in at.button if b.label == "Request pause").click()
        at.run()
        assert any("Pause requested" in s.value for s in at.success)
        cstore = control_store_from_env()
        doc = control.read_pause(cstore)
        assert doc["paused"] is True and doc["by"] == "dashboard" and doc["reason"] == "e2e"
        assert not list(data_bucket.rglob("pause.json")), "the pause must not touch the DATA bucket"

        control.write_ack(cstore, pause_requested_at=doc["requested_at"])
        at.run()
        assert any("acknowledged by bot at" in t.value for t in at.text)
    finally:
        remote._store.clear(); remote._control_store.clear(); remote._start_subscriber.clear()
