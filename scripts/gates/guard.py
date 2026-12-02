"""Claude Code hook: blocks agent actions the rules forbid (docs/repo-structure.md, section G).

Called by .claude/settings.json with the tool call as JSON on stdin.

  guard.py pre    PreToolUse: blocks edits to protected files (G1), reading secrets (G4),
                  and dangerous shell commands (G3). Exit 2 blocks the call; the reason goes to
                  the agent on stderr.
  guard.py post   PostToolUse: after a Python file is edited, runs `make imports` and reports any
                  rule violation to the agent straight away.

Protected file: agents cannot edit it. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

# G1: files only a person may change. Matched against any path, absolute or relative.
PROTECTED = [
    re.compile(p) for p in (
        r"(^|/)\.importlinter$", r"(^|/)Makefile$", r"(^|/)pyproject\.toml$",
        r"(^|/)scripts/gates(/|$)", r"(^|/)\.claude(/|$)", r"(^|/)\.github/workflows(/|$)",
        r"(^|/)\.git(/|$)", r"(^|/)docs/repo-structure\.md$", r"(^|/)CLAUDE\.md$",
    )
]
# Claude's memory notes live under ~/.claude/ but are not rules; everything else there (user
# settings, which could switch hooks off) stays protected.
MEMORY_NOTE = re.compile(r"/\.claude/projects/[^/]+/memory/[^/]+\.md$")
# Shell spellings of the same files, for commands.
PROTECTED_WORDS = re.compile(
    r"\.importlinter|Makefile|pyproject\.toml|scripts/gates|\.claude\b|\.github|\.git/|\.git\b(?!ignore|attributes)"
    r"|repo-structure\.md|CLAUDE\.md")
# Redirections that cannot write a file: merging error output into normal output (2>&1) and
# discarding output (>/dev/null). They are removed before looking for writes.
HARMLESS_REDIRECT = re.compile(r"\d*>&\d|&?\d*>\s*/dev/null")
# Anything in a command that can write, delete or run code against a file. `-c` counts only after an
# interpreter (python -c, sh -c); for uniq, wc, head and friends it is just a flag.
WRITES = re.compile(
    r">|\btee\b|\b(sed|perl|ruby)\b[^|;&\n]*\s-i|--in-place|\bmv\b|\bcp\b|\brm\b|\bln\b|\bchmod\b|\btruncate\b|\btouch\b"
    r"|\bdd\b|\binstall\b|\bpatch\b|\bgit\s+(checkout|restore|rm|mv|apply|stash|clean)\b"
    r"|\b(python3?(\.\d+)?|sh|bash|zsh|perl|ruby|node)\s+(-\S+\s+)*-c\b|<<|\bunlink\b")

# Text that is data, not part of the command: the body of `cat > note.md <<EOF ... EOF` (when the
# note is not a protected file), commit messages, and quoted strings. Quoted strings still count when
# looking for protected names, so `python -c "open('Makefile', 'w')"` stays blocked.
DATA_HEREDOC = re.compile(
    r"(\bcat\s*>>?\s*(\S+)\s*<<-?\s*['\"]?(\w+)['\"]?)[^\n]*\n.*?\n\3[ \t]*(?=\n|$)", re.S)
COMMIT_MESSAGE = re.compile(r"(\bgit\b[^|;&\n]*\bcommit\b[^|;&\n]*?)\s-m\s*(\"(?:[^\"\\]|\\.)*\"|'[^']*')", re.S)
QUOTED = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'", re.S)


def without_data(cmd: str) -> str:
    def heredoc(m: re.Match) -> str:
        target = m.group(2).strip("'\"")
        return m.group(0) if any(r.search(target) for r in PROTECTED) else m.group(1)
    cmd = DATA_HEREDOC.sub(heredoc, cmd)
    while True:
        new = COMMIT_MESSAGE.sub(lambda m: m.group(1) + " -m MSG", cmd)
        if new == cmd:
            return cmd
        cmd = new


# G4: secrets and live data. The tests' fake key path (/nonexistent/...) is removed before checking.
FAKE_PATH = re.compile(r"/nonexistent/\S*")
SECRET_PATH = re.compile(r"(^|/)\.env(?!\.example)(\.|$)|\.pem$|\.key$|\.sqlite3?(-\w+)?$")
SECRET_WORDS = re.compile(r"\.env(?!\.example)\b|\.pem\b|\.key\b|\.sqlite|\bprintenv\b|^\s*env\s*$")
# The live data folder is the repo's own data/, not any folder that happens to be called data.
REPO_DATA_WORD = re.compile(r"(^|[\s'\"=:])(\./)?data(/|\s|$|['\"])")

# G3: commands agents may not run at all.
BANNED_COMMANDS = [
    (re.compile(r"\bgit\s+push\b"), "pushing is not allowed; a person reviews and pushes"),
    (re.compile(r"\bgit\s+config\b(?!\s+(--get|--get-all|--get-regexp|--list|-l)\b)"),
     "changing git config is not allowed (reading it with --get or --list is fine)"),
    (re.compile(r"\bgit\b[^|;&]*\s-c\s+\S*hooks|GIT_CONFIG"), "overriding git config for one command is not allowed"),
    (re.compile(r"--no-verify|\bgit\b[^|;&]*\bcommit\b[^|;&]*\s-[a-zA-Z]*n[a-zA-Z]*\b"), "skipping git hooks is not allowed"),
    (re.compile(r"--force\b|\s-f\b[^|;&]*\b(push|branch)\b|\bgit\s+branch\s+-D\b"), "forcing is not allowed"),
    (re.compile(r"\bgit\s+(merge|rebase|filter-branch|filter-repo|replace|update-ref|worktree|switch)\b"),
     "this git command is not allowed on the migration branch"),
    (re.compile(r"\bgit\s+checkout\s+(-b\s+)?main\b"), "leaving the migration branch is not allowed"),
    (re.compile(r"\b(curl|wget|ssh|scp|rsync|nc|sudo)\b|\bpip3?\s+install\b|\bpython3?\s+-m\s+pip\b"),
     "network access, installs and sudo are not allowed"),
    (re.compile(r"\blint-imports\b[^|;&]*--config\b"), "run the dependency rules through `make imports`"),
]


def block(reason: str) -> None:
    print(f"Blocked by the repo rules (docs/repo-structure.md): {reason}", file=sys.stderr)
    sys.exit(2)


def paths_in(tool_input: dict) -> list[str]:
    keys = ("file_path", "notebook_path", "path")
    found = [str(tool_input[k]) for k in keys if tool_input.get(k)]
    for edit in tool_input.get("edits") or []:
        if isinstance(edit, dict) and edit.get("file_path"):
            found.append(str(edit["file_path"]))
    return found


def project_root(event: dict) -> str:
    return os.path.abspath(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or os.getcwd())


def in_repo_data(path: str, root: str) -> bool:
    """True for the repo's own data/ folder (where the live ledger lives), not any folder named data."""
    full = os.path.normpath(path if os.path.isabs(path) else os.path.join(root, path))
    data = os.path.join(root, "data")
    return full == data or full.startswith(data + os.sep)


def pre(event: dict) -> None:
    tool = event.get("tool_name", "")
    ti = event.get("tool_input") or {}
    paths = paths_in(ti)
    root = project_root(event)

    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        for p in paths:
            if MEMORY_NOTE.search(os.path.normpath(p)):
                continue
            if any(r.search(p) for r in PROTECTED):
                block(f"{p} is protected; rule changes come from a person (G1). "
                      f"If a rule blocks correct work, stop and record it in the migration log.")
    for p in paths + [str(ti.get("pattern", "")) if tool == "Glob" else ""]:
        if p and (SECRET_PATH.search(p) or in_repo_data(p, root)):
            block(f"{p} may hold secrets or live data (G4)")

    if tool == "Bash":
        cmd = str(ti.get("command", ""))
        for pattern, reason in BANNED_COMMANDS:
            if pattern.search(cmd):
                block(reason)
        targets = without_data(cmd)
        unfaked = FAKE_PATH.sub("", targets)
        if SECRET_WORDS.search(unfaked) or REPO_DATA_WORD.search(unfaked) or (root + "/data") in unfaked:
            block("the command touches secrets or live data (G4)")
        actions = QUOTED.sub("Q", HARMLESS_REDIRECT.sub("", targets))
        if PROTECTED_WORDS.search(targets) and WRITES.search(actions):
            block("the command could change a protected file (G1); protected files are read-only to agents")


def post(event: dict) -> None:
    if event.get("tool_name") not in ("Edit", "Write", "MultiEdit"):
        return
    if not any(p.endswith(".py") for p in paths_in(event.get("tool_input") or {})):
        return
    root = os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or "."
    out = subprocess.run(["make", "-s", "imports"], cwd=root, capture_output=True, text=True)
    if out.returncode != 0:
        print("make imports failed after this edit. Fix it before going on:\n"
              + (out.stdout + out.stderr)[-4000:], file=sys.stderr)
        sys.exit(2)


def main(argv: list[str]) -> int:
    event = json.load(sys.stdin)
    {"pre": pre, "post": post}[argv[1]](event)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
