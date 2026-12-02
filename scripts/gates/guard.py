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
# Shell spellings of the same files, for commands.
PROTECTED_WORDS = re.compile(
    r"\.importlinter|Makefile|pyproject\.toml|scripts/gates|\.claude\b|\.github|\.git/|\.git\b(?!ignore|attributes)"
    r"|repo-structure\.md|CLAUDE\.md")
# Anything in a command that can write, delete or run code against a file.
WRITES = re.compile(
    r">|\btee\b|(^|\s)-i\b|--in-place|\bmv\b|\bcp\b|\brm\b|\bln\b|\bchmod\b|\btruncate\b|\btouch\b"
    r"|\bdd\b|\binstall\b|\bpatch\b|\bgit\s+(checkout|restore|rm|mv|apply|stash|clean)\b|(^|\s)-c\s|<<|\bunlink\b")

# G4: secrets and live data.
SECRET_PATH = re.compile(r"(^|/)\.env(?!\.example)(\.|$)|\.pem$|\.key$|(^|/)data(/|$)|\.sqlite3?(-\w+)?$")
SECRET_WORDS = re.compile(r"\.env(?!\.example)\b|\.pem\b|\.key\b|(^|[\s'\"=/:])data/|\.sqlite|\bprintenv\b|^\s*env\s*$")

# G3: commands agents may not run at all.
BANNED_COMMANDS = [
    (re.compile(r"\bgit\s+push\b"), "pushing is not allowed; a person reviews and pushes"),
    (re.compile(r"\bgit\s+config\b|core\.hooksPath"), "changing git config is not allowed"),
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


def pre(event: dict) -> None:
    tool = event.get("tool_name", "")
    ti = event.get("tool_input") or {}
    paths = paths_in(ti)

    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        for p in paths:
            if any(r.search(p) for r in PROTECTED):
                block(f"{p} is protected; rule changes come from a person (G1). "
                      f"If a rule blocks correct work, stop and record it in the migration log.")
    for p in paths + [str(ti.get("pattern", "")) if tool == "Glob" else ""]:
        if p and SECRET_PATH.search(p):
            block(f"{p} may hold secrets or live data (G4)")

    if tool == "Bash":
        cmd = str(ti.get("command", ""))
        for pattern, reason in BANNED_COMMANDS:
            if pattern.search(cmd):
                block(reason)
        if SECRET_WORDS.search(cmd):
            block("the command touches secrets or live data (G4)")
        if PROTECTED_WORDS.search(cmd) and WRITES.search(cmd):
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
