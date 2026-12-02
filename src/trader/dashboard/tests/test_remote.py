"""Remote-mode dashboard: password gate, remote pause, credential isolation and frontend packaging.
No network, no cloud, no Kalshi: the replication and control modules are faked and data lives in tmp
dirs. The tests that render a synced ledger need one written by trader.ledger.write, which the
dashboard may not import (rule A7); they are in tests/integration/test_dashboard.py, which reuses the
fixtures and helpers here."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from trader.dashboard import auth, remote  # noqa: E402

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "pyproject.toml").is_file())   # the repo


APP = str(Path(remote.__file__).with_name("app.py"))


PASSWORD = "correct horse battery staple"


def _iso(seconds_ago=0.0, minutes_ago=0.0):
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago, minutes=minutes_ago)).isoformat()


class Fakes:
    """What the faked replication/control modules saw."""

    def __init__(self):
        self.store = object()              # the DATA store (read-only for the dashboard)
        self.control_store = object()      # the separate CONTROL store (pause.json / ack.json)
        self.ack_state = None              # what read_ack returns (or an Exception to raise)
        self.started = []
        self.pause_calls = []
        self.pause_state = None            # what read_pause returns (or an Exception to raise)
        self.request_error = None
        self.cleared = []


@pytest.fixture()
def env(monkeypatch, tmp_path):
    """Remote mode, tmp data dir, a known password, and faked replication/control modules."""
    data_dir = tmp_path / "dash"
    for k in ("API_KEY_ID", "PRIVATE_KEY_PATH"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DASHBOARD_MODE", "remote")
    monkeypatch.setenv("DASHBOARD_DATA_DIR", str(data_dir))
    monkeypatch.setenv("DASHBOARD_PASSWORD", PASSWORD)
    monkeypatch.setenv("DASHBOARD_SYNC_SECONDS", "30")
    monkeypatch.setenv("LEDGER_FILE", str(tmp_path / "must-not-be-used.sqlite"))
    monkeypatch.setattr(auth, "_sleep", lambda s: None)
    auth._recent_failures.clear()

    fk = Fakes()
    import trader.ledger

    store_mod = types.ModuleType("trader.dashboard.stores")
    store_mod.store_from_env = lambda: fk.store
    store_mod.control_store_from_env = lambda: fk.control_store

    sub = types.ModuleType("trader.ledger.replication.subscriber")
    sub.start_background = lambda store, dest, interval=30: fk.started.append((store, dest, interval))

    def read_state(dest):
        p = Path(dest) / "sync_state.json"
        return json.loads(p.read_text()) if p.exists() else None
    sub.read_state = read_state

    control = types.ModuleType("trader.ledger.control")

    def request_pause(store, by, reason=""):
        assert store is fk.control_store, "pause must go through the CONTROL store"
        if fk.request_error:
            raise fk.request_error
        fk.pause_calls.append((store, by, reason))

    def read_pause(store):
        assert store is fk.control_store, "pause must be read from the CONTROL store"
        if isinstance(fk.pause_state, Exception):
            raise fk.pause_state
        return fk.pause_state

    def read_ack(store):
        assert store is fk.control_store, "pause/ack must go through the CONTROL store"
        if isinstance(fk.ack_state, Exception):
            raise fk.ack_state
        return fk.ack_state
    control.request_pause, control.read_pause, control.read_ack = request_pause, read_pause, read_ack
    control.clear_pause = lambda store: fk.cleared.append(store)

    # A module registered under its full name is what `from a.b.c import x` finds; no parent needed.
    for name, mod in (("trader.dashboard.stores", store_mod),
                      ("trader.ledger.replication.subscriber", sub), ("trader.ledger.control", control)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(trader.ledger, "control", control, raising=False)
    remote._store.clear()
    remote._control_store.clear()
    remote._start_subscriber.clear()

    fk.data_dir = data_dir
    return fk


def _run():
    return AppTest.from_file(APP, default_timeout=30).run()


def _login(at, pw=PASSWORD):
    at.text_input[0].set_value(pw)
    at.button[0].click()
    return at.run()


def _text(at):
    """Everything user-visible, flattened, to assert that something does NOT appear."""
    parts = []
    for coll in (at.title, at.markdown, at.caption, at.info, at.warning, at.error, at.success, at.text):
        parts += [str(e.value) for e in coll]
    parts += [f"{m.label} {m.value}" for m in at.metric]
    parts += [t.label for t in at.tabs]
    return "\n".join(parts)


def _shows_data(at):
    return len(at.tabs) > 0 or len(at.metric) > 0 or len(at.dataframe) > 0


def test_check_password_unit():
    assert auth.check_password("abc", "abc")
    assert not auth.check_password("abd", "abc")
    assert not auth.check_password("", "")                  # unset password never matches
    assert not auth.check_password("abc", "")
    assert auth.check_password("pässwörd✓", "pässwörd✓")


def test_sync_error_before_any_data(env):
    env.data_dir.mkdir(parents=True)
    (env.data_dir / "sync_state.json").write_text(json.dumps(
        {"error": "NoSuchBucket", "consecutive_errors": 2, "generated_at": None, "last_ok_at": None}))
    at = _login(_run())
    assert not at.exception
    assert any("NoSuchBucket" in w.value and "no successful sync yet" in w.value for w in at.warning)
    assert any("Waiting for the first data" in i.value for i in at.info)


def test_unstartable_sync_is_reported_not_raised(env, monkeypatch):
    def boom():
        raise RuntimeError("replication is not configured")
    sys.modules["trader.dashboard.stores"].store_from_env = boom
    at = _login(_run())
    assert not at.exception
    assert any("Could not start the background sync" in e.value for e in at.error)


def test_sync_seconds_parsing(monkeypatch):
    monkeypatch.setenv("DASHBOARD_SYNC_SECONDS", "45")
    assert remote.sync_seconds() == 45
    monkeypatch.setenv("DASHBOARD_SYNC_SECONDS", "junk")
    assert remote.sync_seconds() == remote.DEFAULT_SYNC_SECONDS == 10
    monkeypatch.setenv("DASHBOARD_SYNC_SECONDS", "0")
    assert remote.sync_seconds() == remote.MIN_SYNC_SECONDS
    monkeypatch.delenv("DASHBOARD_DATA_DIR", raising=False)
    assert remote.data_dir() == "/tmp/kalshi-dashboard"


# The bot: every engine module that schedules, decides, orders or settles.
BOT_MODULES = tuple(f"trader.engine.{m}" for m in (
    "__main__", "runner", "cycle", "orders", "settlement", "health", "planner", "killswitch", "records",
    "state", "admin", "publish", "restore", "preflight"))


# The dashboard imports no engine module at all (rule A1), not even the bot's settings or store glue.
ENGINE_MODULES = ("trader.engine",) + BOT_MODULES + tuple(f"trader.engine.{m}" for m in (
    "alerts", "liveness", "nba_scheduler", "portfolio", "replicate", "settings", "sizing"))


FORBIDDEN_PREFIXES = ("kalshi", "trader.kalshi", "trader.engine", "agent_trader", "apscheduler") + BOT_MODULES


def _imports_of(path):
    tree = ast.parse(Path(path).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            yield base
            for a in node.names:
                yield f"{base}.{a.name}"


def test_dashboard_sources_never_import_kalshi_or_the_bot():
    for f in Path(remote.__file__).parent.glob("*.py"):
        for name in _imports_of(f):
            assert not name.startswith(FORBIDDEN_PREFIXES), f"{f.name} imports {name}"
        tree = ast.parse(f.read_text())
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        used |= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        used |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        assert "clear_pause" not in used, f"{f.name} must not expose resume"


_ISOLATION_SCRIPT = r"""
import os, sys
for k in ("API_KEY_ID", "PRIVATE_KEY_PATH"):
    assert k not in os.environ
from streamlit.testing.v1 import AppTest
at = AppTest.from_file(sys.argv[1], default_timeout=60).run()
assert not at.exception, at.exception
BOT = set(sys.argv[2].split(","))
bad = sorted(m for m in sys.modules if m.split(".")[0] in ("kalshi", "agent_trader", "apscheduler")
             or m.split(".")[:2] in (["trader", "kalshi"], ["trader", "engine"]) or m in BOT)
assert not bad, bad
print("ISOLATION_OK", len(at.tabs))
"""


def test_remote_app_imports_and_runs_without_kalshi_credentials(tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in ("API_KEY_ID", "PRIVATE_KEY_PATH")}
    env.update(DASHBOARD_MODE="remote", DASHBOARD_DATA_DIR=str(tmp_path / "d"),
               REPLICATION_LOCAL_DIR=str(tmp_path / "bucket"),
               PYTHONPATH=str(ROOT / "src"))                 # as in the frontend image: no old packages
    env.pop("DASHBOARD_PASSWORD", None)                        # also proves the refusal path needs no secrets
    out = subprocess.run([sys.executable, "-c", _ISOLATION_SCRIPT, APP, ",".join(BOT_MODULES)], env=env,
                         cwd=str(tmp_path),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and "ISOLATION_OK" in out.stdout, out.stdout + out.stderr

    env["DASHBOARD_PASSWORD"] = PASSWORD
    out = subprocess.run([sys.executable, "-c", _ISOLATION_SCRIPT, APP, ",".join(BOT_MODULES)], env=env,
                         cwd=str(tmp_path),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and "ISOLATION_OK" in out.stdout, out.stdout + out.stderr


def _dockerfile():
    return (ROOT / "Dockerfile.frontend").read_text()


def test_dockerfile_frontend_runs_as_non_root_with_a_healthcheck():
    d = _dockerfile()
    assert d.startswith("#") and "FROM python:3.13-slim" in d
    users = re.findall(r"^USER\s+(\S+)", d, re.M)
    assert users and users[-1] not in ("root", "0")
    assert "HEALTHCHECK" in d and "/_stcore/health" in d
    assert "DASHBOARD_MODE=remote" in d
    assert "--server.address=0.0.0.0" in d and "8501" in d
    assert re.search(r"^HEALTHCHECK", d, re.M).start() > re.search(r"^USER", d, re.M).start()


def test_dockerfile_frontend_copies_no_secrets_and_installs_no_trading_requirements():
    d = _dockerfile()
    code = "\n".join(line for line in d.splitlines() if not line.lstrip().startswith("#"))
    copies = re.findall(r"^(?:COPY|ADD)\s+(.*)$", code, re.M)
    assert copies
    for c in copies:
        assert ".env" not in c and ".pem" not in c and ".key" not in c
        assert not re.search(r"(^|\s)\.\s+\S*\.?\s*$", c), f"copies the whole repo: {c}"   # no `COPY . .`
        for banned in ("kalshi", "agent_trader", "deploy", "data", "requirements.txt", "requirements-dashboard"):
            assert not re.search(rf"(^|\s){re.escape(banned)}(/|\s|$)", c), f"{banned} in COPY {c}"
    installs = re.findall(r"pip install\s+(.*)", code)
    assert installs == ["-r requirements-frontend.txt"]
    assert "requirements.txt" not in code.replace("requirements-frontend.txt", "")


def test_frontend_requirements_contain_nothing_that_can_trade():
    reqs = [re.split(r"[<>=\s#]", ln.strip(), maxsplit=1)[0].lower()
            for ln in (ROOT / "requirements-frontend.txt").read_text().splitlines()
            if ln.strip() and not ln.strip().startswith("#")]
    assert {"streamlit", "pandas", "boto3"} <= set(reqs)
    for banned in ("cryptography", "apscheduler", "requests", "anthropic", "pydantic", "kalshi"):
        assert banned not in reqs


def test_the_files_the_dockerfile_copies_exist_and_the_root_dockerignore_still_protects_secrets():
    copied = re.findall(r"^COPY\s+(\S+)\s", _dockerfile(), re.M)
    assert "src/trader/dashboard" in copied and (ROOT / "src" / "trader" / "dashboard" / "app.py").exists()
    for c in copied:
        assert (ROOT / c).exists(), c
    assert (ROOT / ".streamlit" / "config.toml").exists()
    ignore = (ROOT / ".dockerignore").read_text().split()
    for must in (".env", "*.pem", "data/", "*.sqlite"):
        assert must in ignore


def test_streamlit_config_hardening():
    cfg = (ROOT / ".streamlit" / "config.toml").read_text()
    assert re.search(r"^headless\s*=\s*true", cfg, re.M)
    assert re.search(r"^gatherUsageStats\s*=\s*false", cfg, re.M)
    assert re.search(r"^enableXsrfProtection\s*=\s*true", cfg, re.M)
    assert re.search(r'^toolbarMode\s*=\s*"minimal"', cfg, re.M)
    assert not re.search(r"^address\s*=", cfg, re.M)           # a local `streamlit run` must stay on localhost


@pytest.fixture()
def fake_clock(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(auth, "_clock", lambda: t[0])
    auth._recent_failures.clear()
    yield t
    auth._recent_failures.clear()


def test_budget_is_process_wide_rolling_and_rejects_rather_than_delays(fake_clock):
    assert auth.LOGIN_BUDGET == 10 and auth.LOGIN_WINDOW_SECONDS == 300
    stamps = [auth._reserve_attempt() for _ in range(auth.LOGIN_BUDGET)]
    assert all(s is not None for s in stamps)
    assert auth._reserve_attempt() is None                       # the 11th is rejected outright
    fake_clock[0] += auth.LOGIN_WINDOW_SECONDS - 1
    assert auth._reserve_attempt() is None                       # still inside the window
    fake_clock[0] += 2
    assert auth._reserve_attempt() is not None                   # the old failures aged out
    # rolling, not a fixed bucket: only slots that actually aged out are free again
    assert auth.recent_failure_count() == 1


def test_a_successful_sign_in_hands_its_slot_back(fake_clock):
    stamp = auth._reserve_attempt()
    assert auth.recent_failure_count() == 1
    auth._release_attempt(stamp)
    assert auth.recent_failure_count() == 0
    auth._release_attempt(stamp)                                 # releasing twice is harmless


def test_budget_is_thread_safe_and_never_overshoots(fake_clock):
    import threading
    got, lock = [], threading.Lock()

    def worker():
        r = auth._reserve_attempt()
        with lock:
            got.append(r)
    threads = [threading.Thread(target=worker) for _ in range(60)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(1 for g in got if g is not None) == auth.LOGIN_BUDGET


def test_plain_strips_control_characters_and_non_strings():
    assert remote.plain("a\x00b\r\nc d") == "a b c d"
    assert remote.plain(None) == "" and remote.plain(12345) == "12345" and remote.plain({"x": 1}).startswith("{")
    assert remote.plain("x" * 500, 10) == "x" * 9 + "…"


def test_pause_status_pure_logic():
    now = datetime(2026, 10, 29, 18, 0, 0, tzinfo=timezone.utc)
    iso = lambda s: (now - timedelta(seconds=s)).isoformat()
    req = {"paused": True, "requested_at": iso(61), "by": "dashboard", "reason": ""}
    assert remote.pause_status(req, None, None, None, now)["warn_no_ack"] is True
    req["requested_at"] = iso(60)
    assert remote.pause_status(req, None, None, None, now)["warn_no_ack"] is False
    req["requested_at"] = "garbage"                                                    # unreadable time: warn
    assert remote.pause_status(req, None, None, None, now)["warn_no_ack"] is True
    ack = {"acked_at": iso(1), "pause_requested_at": "2020-01-01T00:00:00+00:00", "latched": True}
    st_ = remote.pause_status({**req, "requested_at": iso(500)}, None, ack, None, now)
    assert st_["ack"] == "acked" and not st_["warn_no_ack"]
    assert any("(for the request at 2020" in line for line in st_["lines"])            # ack is for an older request
    assert remote.pause_status(None, None, None, None, now)["state"] == "not_requested"
    assert remote.pause_status(None, None, ack, None, now)["state"] == "latched_only"  # bucket flag gone, bot latched
    assert remote.pause_status(None, "boom", None, None, now)["state"] == "unknown"
    assert remote.pause_status(req, None, None, "ack unreadable", now)["ack"] == "unknown"


def test_remote_module_uses_only_the_documented_control_names():
    tree = ast.parse(Path(remote.__file__).read_text())    # code only, no docstrings
    used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Name) and n.value.id == "control"}
    assert used == {"read_pause", "read_ack", "request_pause"}, used


def test_sync_interval_default_is_10_everywhere():
    docker = re.search(r"DASHBOARD_SYNC_SECONDS=(\d+)", _dockerfile())
    env_ex = re.search(r"^DASHBOARD_SYNC_SECONDS=(\d+)", (ROOT / ".env.frontend.example").read_text(), re.M)
    assert int(docker.group(1)) == int(env_ex.group(1)) == remote.DEFAULT_SYNC_SECONDS == 10
    docs = (ROOT / "docs" / "frontend-deployment.md").read_text()
    assert "`10` everywhere" in docs


def test_frontend_docs_state_the_real_thresholds_and_key_model():
    docs = (ROOT / "docs" / "frontend-deployment.md").read_text()
    assert not re.search(r"\b(90|300) ?s\b", docs)
    for needle in ("up to 60 s", "60 - 180 s", "over 180 s", "clock skew between hosts", "Bot alive",
                   "read only", "CONTROL", "ack.json", "What a leaked frontend key or password can do",
                   "cannot resume"):
        assert needle in docs, needle
