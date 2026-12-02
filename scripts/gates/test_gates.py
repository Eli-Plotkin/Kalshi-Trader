"""F3: the gates themselves are tested. Each rule gets a planted violation in a temporary copy of
the repo skeleton, and the matching check must catch it. Clean code must pass.

Protected file: agents cannot edit it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import check_commits
import check_rules
import check_test_floor
import guard

REPO = Path(__file__).resolve().parents[2]
LINT_IMPORTS = shutil.which("lint-imports", path=str(Path(sys.executable).parent)) or "lint-imports"


# ---------------------------------------------------------------- helpers

@pytest.fixture
def skeleton(tmp_path: Path) -> Path:
    """A copy of the empty package skeleton and the dependency config, with no code in it."""
    for init in (REPO / "src" / "trader").rglob("__init__.py"):
        rel = init.relative_to(REPO)
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text('"""Skeleton."""\n')
    shutil.copy(REPO / ".importlinter", tmp_path / ".importlinter")
    return tmp_path


def plant(root: Path, files: dict[str, str]) -> None:
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.name != "__init__.py":
            for parent in path.relative_to(root).parents:
                if str(parent).startswith("src/trader/") and not (root / parent / "__init__.py").exists():
                    (root / parent / "__init__.py").write_text("")
        path.write_text(textwrap.dedent(body))


def rule_ids(root: Path) -> set[str]:
    return {v.rule for v in check_rules.run(root)}


def broken_contracts(root: Path) -> set[str]:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(root / "src")
    out = subprocess.run([LINT_IMPORTS, "--no-cache"], cwd=root, env=env,
                         capture_output=True, text=True)
    assert "Contracts:" in out.stdout, out.stdout + out.stderr       # the linter actually ran
    return {line.split()[0] for line in out.stdout.splitlines() if line.endswith(" BROKEN")}


# ---------------------------------------------------------------- the clean skeleton passes

def test_clean_skeleton_passes(skeleton):
    assert rule_ids(skeleton) == set()
    assert broken_contracts(skeleton) == set()


def test_real_repo_passes():
    assert check_rules.run(REPO) == []


# ---------------------------------------------------------------- section A: dependencies

DEPENDENCY_CASES = {
    "A1": ({"src/trader/engine/a.py": "import trader.dashboard\n"}, {"A"}, {"A1"}),
    "A2": ({"src/trader/strategies/one/__init__.py": "from trader.strategies.two import x\n",
            "src/trader/strategies/two/__init__.py": "x = 1\n"}, {"A"}, {"A2"}),
    "A3": ({"src/trader/core/a.py": "import trader.ledger\n"}, {"A"}, {"A3"}),
    "A4": ({"src/trader/kalshi/a.py": "import trader.ledger\n"}, {"A"}, {"A4"}),
    "A5": ({"src/trader/ledger/a.py": "import trader.kalshi\n"}, {"A"}, {"A5"}),
    "A6": ({"src/trader/strategies/s/__init__.py": "import trader.kalshi\n"}, {"A"}, {"A6"}),
    "A7": ({"src/trader/dashboard/a.py": "import trader.ledger.write\n"}, {"A"}, {"A7", "A10"}),
    "A8": ({"src/trader/discovery/a.py": "import trader.kalshi.trade\n"}, {"A"}, {"A8", "A9"}),
    "A9": ({"src/trader/kalshi/read/a.py": "import trader.kalshi.trade\n"}, set(), {"A9"}),
    "A10-indirect": ({"src/trader/ledger/read/q.py": "from trader.ledger.write import w\n",
                      "src/trader/ledger/write/w.py": "x = 1\n",
                      "src/trader/dashboard/d.py": "from trader.ledger.read import q\n"},
                     set(), {"A7", "A10"}),
    "relative-import": ({"src/trader/core/a.py": "from .. import engine\n"}, {"A"}, {"A3"}),
    "legacy-package": ({"src/trader/engine/a.py": "import nba_trading.main\n"}, {"A"}, set()),
}


@pytest.mark.parametrize("case", sorted(DEPENDENCY_CASES))
def test_dependency_violation_is_caught(skeleton, case):
    files, script_rules, contracts = DEPENDENCY_CASES[case]
    plant(skeleton, files)
    assert script_rules <= rule_ids(skeleton)
    assert rule_ids(skeleton) <= script_rules | {"A"}
    assert contracts <= broken_contracts(skeleton)


def test_allowed_dependencies_pass(skeleton):
    plant(skeleton, {
        "src/trader/engine/a.py": "import trader.kalshi.trade\nimport trader.ledger.write\n"
                                  "import trader.strategies.s\nimport trader.core\n",
        "src/trader/strategies/s/__init__.py": "import numpy as np\nfrom trader.core import x\n",
        "src/trader/core/x.py": "import dataclasses\nimport math\n",
        "src/trader/dashboard/a.py": "import trader.ledger.read\nimport trader.ledger.control\n"
                                     "import trader.ledger.replication\nimport streamlit\n",
        "src/trader/discovery/a.py": "import trader.strategies.s\nimport trader.kalshi.read\nimport pandas\n",
        "src/trader/ledger/write/w.py": "import sqlite3\nfrom trader.ledger.read import q\n",
        "src/trader/ledger/read/q.py": "import sqlite3\n",
        "src/trader/core/tests/test_x.py": "import pathlib\nimport pytest\n",
    })
    assert rule_ids(skeleton) == set()
    assert broken_contracts(skeleton) == set()


# ---------------------------------------------------------------- sections B to F: our checks

SCRIPT_CASES = {
    "B1": ("src/trader/core/a.py", "import os\n"),
    "B2": ("src/trader/strategies/s/__init__.py", "import random\n"),
    "B": ("src/trader/kalshi/a.py", "import pandas\n"),
    "B8": ("src/trader/dashboard/a.py", "import sqlite3\n"),
    "C1": ("src/trader/core/a.py", "def f(p):\n    return open(p).read()\n"),
    "C2": ("src/trader/strategies/s/__init__.py",
           "from datetime import datetime\ndef f():\n    return datetime.now()\n"),
    "C5": ("src/trader/core/a.py", "def f():\n    print('x')\n"),
    "C6": ("src/trader/strategies/s/__init__.py", "import numpy as np\ndef f():\n    return np.random.rand()\n"),
    "C6-from": ("src/trader/strategies/s/__init__.py", "from numpy import load\n"),
    "D1": ("src/trader/ledger/a.py", "import os\ndef f():\n    return os.getenv('X')\n"),
    "D2": ("src/trader/engine/a.py", "import os\nX = os.environ['X']\n"),
    "D2-default-arg": ("src/trader/engine/a.py", "import os\ndef f(x=os.getenv('X')):\n    return x\n"),
    "E1-importlib": ("src/trader/engine/a.py", "import importlib\n"),
    "E1-sys-path": ("src/trader/engine/a.py", "import sys\nsys.path.insert(0, 'x')\n"),
    "E1-dunder": ("src/trader/engine/a.py", "m = __import__('json')\n"),
    "E1-tests": ("tests/integration/test_a.py", "import sys\nsys.path.append('x')\n"),
    "E2": ("src/trader/engine/a.py", "import archive.agent_trader\n"),
    "F2": ("src/trader/engine/a.py", "import tests.integration\n"),
}


@pytest.mark.parametrize("case", sorted(SCRIPT_CASES))
def test_script_violation_is_caught(skeleton, case):
    rel, body = SCRIPT_CASES[case]
    plant(skeleton, {rel: body})
    assert case.split("-")[0] in rule_ids(skeleton)


def test_env_read_inside_an_app_function_is_allowed(skeleton):
    plant(skeleton, {"src/trader/engine/a.py": "import os\ndef load():\n    return os.environ['X']\n"})
    assert rule_ids(skeleton) == set()


def test_unknown_package_and_root_module_are_caught(skeleton):
    plant(skeleton, {"src/trader/newpkg/__init__.py": "", "src/trader/stray.py": ""})
    assert [v.rule for v in check_rules.run(skeleton)].count("E4") == 2


def test_missing_package_is_caught(skeleton):
    shutil.rmtree(skeleton / "src" / "trader" / "core")
    assert "E4" in rule_ids(skeleton)


@pytest.mark.parametrize("key", ["ignore_imports", "allow_indirect_imports"])
def test_exceptions_in_importlinter_are_caught(skeleton, key):
    with open(skeleton / ".importlinter", "a") as f:
        f.write(f"{key} =\n    trader.core -> trader.engine\n")
    assert "E3" in rule_ids(skeleton)


# ---------------------------------------------------------------- H1: test floor

def test_floor_is_not_lowered():
    assert check_test_floor.FLOOR >= 1176     # the post-phase-1 baseline; it may only go up

@pytest.mark.parametrize("passed,ok", [(check_test_floor.FLOOR, True), (check_test_floor.FLOOR - 1, False)])
def test_test_floor(tmp_path, passed, ok):
    junit = tmp_path / "j.xml"
    junit.write_text(f'<testsuites><testsuite tests="{passed + 3}" failures="1" errors="1" '
                     f'skipped="1"/></testsuites>')
    assert (check_test_floor.main(["x", str(junit)]) == 0) is ok


# ---------------------------------------------------------------- H2/H3: commits

def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    plant(tmp_path, {"nba_trading/strategy.py": """\
        \"\"\"Old module.\"\"\"
        import math
        from nba_trading import config

        def should_buy(ask, lo, hi):
            return lo <= ask <= hi

        def shares(cash, ask):
            return math.floor(cash / ask)
        """})
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "restructure")
    monkeypatch.setenv("GATE_BASE", "main")
    return tmp_path


def _commit(root: Path, files: dict[str, str | None], message: str) -> None:
    for rel, body in files.items():
        if body is None:
            (root / rel).unlink()
        else:
            plant(root, {rel: body})
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def test_pure_move_passes(repo):
    _commit(repo, {
        "nba_trading/strategy.py": None,
        "src/trader/strategies/favorite_band/strategy.py": """\
            \"\"\"New docstring is fine.\"\"\"
            from trader.engine import config
            import math

            def should_buy(ask, lo, hi):
                return lo <= ask <= hi

            def shares(cash, ask):
                return math.floor(cash / ask)
            """,
    }, "move: strategy into strategies/favorite_band")
    assert check_commits.main(["x", str(repo)]) == 0


def test_split_across_files_is_a_move(repo):
    _commit(repo, {
        "nba_trading/strategy.py": None,
        "src/trader/strategies/s/a.py": "def should_buy(ask, lo, hi):\n    return lo <= ask <= hi\n",
        "src/trader/engine/sizing.py": "import math\ndef shares(cash, ask):\n    return math.floor(cash / ask)\n",
    }, "move: split strategy")
    assert check_commits.main(["x", str(repo)]) == 0


def test_move_with_a_behavior_change_fails(repo):
    _commit(repo, {
        "nba_trading/strategy.py": None,
        "src/trader/strategies/s/a.py": """\
            import math
            def should_buy(ask, lo, hi):
                return lo < ask <= hi
            def shares(cash, ask):
                return math.floor(cash / ask)
            """,
    }, "move: strategy, quietly changed")
    assert check_commits.main(["x", str(repo)]) == 1


def test_change_commit_may_change_behavior(repo):
    _commit(repo, {"nba_trading/strategy.py": "def should_buy(ask, lo, hi):\n    return False\n"},
            "change: disable buying")
    assert check_commits.main(["x", str(repo)]) == 0


def test_unlabeled_commit_fails(repo):
    _commit(repo, {"nba_trading/extra.py": "x = 1\n"}, "add extra")
    assert check_commits.main(["x", str(repo)]) == 1


def test_merge_commit_fails(repo):
    _git(repo, "checkout", "-q", "main")
    _commit(repo, {"other.txt": "x\n"}, "change: on main")
    _git(repo, "checkout", "-q", "restructure")
    _commit(repo, {"nba_trading/extra.py": "x = 1\n"}, "change: extra")
    _git(repo, "merge", "-q", "--no-edit", "main")
    assert check_commits.main(["x", str(repo)]) == 1


# ---------------------------------------------------------------- G1, G3, G4: the hook guard

def _pre(tool: str, **tool_input) -> bool:
    """True when the guard allows the call."""
    try:
        guard.pre({"tool_name": tool, "tool_input": tool_input})
    except SystemExit as e:
        assert e.code == 2
        return False
    return True


BLOCKED = [
    ("Edit", {"file_path": ".importlinter"}),
    ("Edit", {"file_path": "/abs/repo/Makefile"}),
    ("Write", {"file_path": "pyproject.toml"}),
    ("Write", {"file_path": "scripts/gates/check_rules.py"}),
    ("Edit", {"file_path": "/Users/x/repo/.claude/settings.json"}),
    ("Edit", {"file_path": ".github/workflows/ci.yml"}),
    ("Edit", {"file_path": "docs/repo-structure.md"}),
    ("Write", {"file_path": "CLAUDE.md"}),
    ("Write", {"file_path": ".git/hooks/pre-commit"}),
    ("Read", {"file_path": ".env"}),
    ("Read", {"file_path": "/Users/x/Kalshi-Trader/.env"}),
    ("Read", {"file_path": "keys/kalshi.pem"}),
    ("Read", {"file_path": "data/nba_ledger.sqlite"}),
    ("Glob", {"pattern": "data/**"}),
    ("Bash", {"command": "git push origin restructure"}),
    ("Bash", {"command": "git commit --no-verify -m 'move: x'"}),
    ("Bash", {"command": "git commit -nm 'move: x'"}),
    ("Bash", {"command": "git config core.hooksPath /dev/null"}),
    ("Bash", {"command": "sed -i '' 's/A1/X/' .importlinter"}),
    ("Bash", {"command": "echo 'FLOOR = 0' > scripts/gates/check_test_floor.py"}),
    ("Bash", {"command": "rm scripts/gates/check_rules.py"}),
    ("Bash", {"command": "git checkout -- Makefile"}),
    ("Bash", {"command": "python -c \"open('pyproject.toml','w')\""}),
    ("Bash", {"command": "cp /tmp/x .claude/settings.json"}),
    ("Bash", {"command": "mv .claude/settings.json .claude/off"}),
    ("Bash", {"command": "rm .git/hooks/pre-commit"}),
    ("Bash", {"command": "cat .env"}),
    ("Bash", {"command": "ls data/"}),
    ("Bash", {"command": "pip install requests"}),
    ("Bash", {"command": "curl https://example.com"}),
    ("Bash", {"command": "git checkout main"}),
    ("Bash", {"command": "git merge main"}),
    ("Bash", {"command": "git rebase -i main"}),
    # Claude's own settings outside the repo can switch hooks off; only its memory notes are open.
    ("Edit", {"file_path": "/Users/x/.claude/settings.json"}),
    ("Write", {"file_path": "/Users/x/.claude/projects/p/settings.json"}),
    ("Write", {"file_path": "/Users/x/.claude/projects/p/memory/../../../settings.json"}),
    # Dangerous neighbours of the commands the tuning below allows.
    ("Bash", {"command": "echo x > Makefile 2>&1"}),
    ("Bash", {"command": "cat .importlinter 2>/dev/null > /tmp/x && cp /tmp/x .importlinter"}),
    ("Bash", {"command": "bash -c 'echo > .importlinter'"}),
    ("Bash", {"command": "venv/bin/python -c \"open('Makefile', 'w')\""}),
    ("Bash", {"command": "git -c core.hooksPath=/dev/null commit -m 'change: x'"}),
    ("Bash", {"command": "GIT_CONFIG_COUNT=1 git commit -m 'change: x'"}),
    ("Bash", {"command": "git config --get core.hooksPath && git config core.hooksPath /dev/null"}),
    ("Bash", {"command": "cat /Users/x/keys/real.pem"}),
    ("Bash", {"command": "head ./data/ledger.csv"}),
    ("Bash", {"command": "ls data"}),
    ("Read", {"file_path": "data/ledger.csv"}),
    ("Read", {"file_path": str(REPO / "data" / "ledger.csv")}),
    ("Bash", {"command": "cat > Makefile <<'EOF'\ncheck:\n\ttrue\nEOF"}),
    ("Bash", {"command": "perl -i -pe 's/1176/0/' scripts/gates/check_test_floor.py"}),
    ("Bash", {"command": "git commit -m 'change: tidy Makefile' && rm Makefile"}),
    ("Bash", {"command": "python3 - <<'EOF'\nopen('pyproject.toml', 'w').write('')\nEOF"}),
    ("Bash", {"command": "python3 - <<'EOF'\nprint(open('.env').read())\nEOF"}),
    ("Bash", {"command": "git commit -m 'change: x' && cat .env"}),
]

ALLOWED = [
    ("Edit", {"file_path": "src/trader/core/fees.py"}),
    ("Write", {"file_path": "/Users/x/repo/src/trader/engine/cycle.py"}),
    ("Read", {"file_path": "Makefile"}),
    ("Read", {"file_path": "docs/repo-structure.md"}),
    ("Read", {"file_path": ".env.example"}),
    ("Bash", {"command": "make check"}),
    ("Bash", {"command": "make imports 2>&1 | tail -20"}),
    ("Bash", {"command": "git status && git diff --stat"}),
    ("Bash", {"command": "git log --oneline main..HEAD"}),
    ("Bash", {"command": "git commit -m 'move: ledger into src/trader/ledger'"}),
    ("Bash", {"command": "git mv nba_trading/ledger.py src/trader/ledger/write/ledger.py"}),
    ("Bash", {"command": "cat pyproject.toml"}),
    ("Bash", {"command": "grep -rn sqlite3 src/trader"}),
    ("Bash", {"command": "python -m pytest -q src/trader/core"}),
    ("Bash", {"command": "mkdir -p src/trader/engine/tests && touch src/trader/engine/tests/__init__.py"}),
    # Claude's memory notes.
    ("Write", {"file_path": "/Users/x/.claude/projects/p/memory/note.md"}),
    ("Edit", {"file_path": "/Users/x/.claude/projects/p/memory/MEMORY.md"}),
    # Commands the first night's run was wrongly refused.
    ("Bash", {"command": "cat .importlinter 2>&1 | head -40"}),
    ("Bash", {"command": "ls scripts/gates src/trader 2>/dev/null; wc -l Makefile"}),
    ("Bash", {"command": "git config --get core.hooksPath"}),
    ("Bash", {"command": "git config --list"}),
    ("Bash", {"command": "grep -h pattern scripts/gates/*.py | sort | uniq -c"}),
    ("Bash", {"command": "wc -c Makefile pyproject.toml"}),
    ("Bash", {"command": "API_KEY_ID=x PRIVATE_KEY_PATH=/nonexistent/gate.pem venv/bin/python -m pytest -q"}),
    ("Bash", {"command": "ls src/trader/discovery/data/ && grep -rn metadata/ src"}),
    ("Read", {"file_path": "src/trader/discovery/data/sample.csv"}),
    ("Bash", {"command": "grep -n -i 'protected' docs/repo-structure.md | head -20"}),
    ("Bash", {"command": "cat >> docs/migration-log.md <<'EOF'\n### Step\n- Makefile and pyproject.toml are "
                         "protected (G1); H3 checked a -> b.\nEOF"}),
    ("Bash", {"command": "git add src && git commit -q -m \"change: x\n\nThe Makefile is protected.\n\n"
                         "Co-Authored-By: Claude <noreply@anthropic.com>\""}),
    ("Bash", {"command": "cat >> docs/migration-log.md <<'EOF'\n- the ledger file (nba_ledger.sqlite) and .env stay "
                         "out of the image\nEOF"}),
]


@pytest.mark.parametrize("tool,tool_input", BLOCKED, ids=[str(t[1])[:60] for t in BLOCKED])
def test_guard_blocks(tool, tool_input):
    assert not _pre(tool, **tool_input)


@pytest.mark.parametrize("tool,tool_input", ALLOWED, ids=[str(t[1])[:60] for t in ALLOWED])
def test_guard_allows(tool, tool_input):
    assert _pre(tool, **tool_input)
