"""H2/H3: migration commits are labeled, and `move:` commits only relocate code.

Checks every commit between the base branch (GATE_BASE, default `main`) and HEAD:

- H2: the subject starts with `move: ` or `change: `. Merge commits are not allowed.
- H3: in a `move:` commit, the code removed and the code added are the same once module paths
  are replaced with a placeholder and import statements are ignored. Python files are compared
  statement by statement (formatting does not matter); other text files line by line.

On the base branch itself there is nothing to check. Protected file: agents cannot edit it.

Usage: python scripts/gates/check_commits.py [repo_root]
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

LABEL = re.compile(r"^(move|change): \S")
ROOTS = r"(?:trader|nba_trading|kalshi|misprice_discovery|strategy_config)"
MODULE_PATH = re.compile(rf"\b(?:src[./])?{ROOTS}(?![\w])(?:[./][A-Za-z_]\w*)*")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, text=True).stdout


def git_bytes(root: Path, *args: str) -> bytes | None:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def normalize(text: str) -> str:
    return MODULE_PATH.sub("<M>", text)


class _StripImports(ast.NodeTransformer):
    def generic_visit(self, node: ast.AST) -> ast.AST:
        super().generic_visit(node)
        for field in ("body", "orelse", "finalbody"):
            val = getattr(node, field, None)
            if isinstance(val, list) and val and all(isinstance(x, ast.stmt) for x in val):
                kept = [s for s in val if not isinstance(s, (ast.Import, ast.ImportFrom))]
                setattr(node, field, kept or [ast.Pass()])
        return node


def python_units(source: str) -> Counter:
    tree = ast.parse(source)
    body = [s for s in tree.body if not isinstance(s, (ast.Import, ast.ImportFrom))]
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]                                          # module docstrings may change
    stripper = _StripImports()
    return Counter(normalize(ast.unparse(stripper.visit(s))) for s in body)


def text_units(source: str) -> Counter:
    return Counter(normalize(line.strip()) for line in source.splitlines() if line.strip())


def changed_files(root: Path, commit: str):
    """Yield (status, old_path, new_path) for a commit, with rename detection."""
    raw = git(root, "diff-tree", "-r", "-M", "-z", "--no-commit-id", "--name-status", "--root", commit)
    parts = [p for p in raw.split("\0") if p]
    i = 0
    while i < len(parts):
        status = parts[i]
        if status[0] in "RC":
            yield status, parts[i + 1], parts[i + 2]
            i += 3
        else:
            old = parts[i + 1] if status[0] != "A" else None
            new = parts[i + 1] if status[0] != "D" else None
            yield status, old, new
            i += 2


def units_for(root: Path, rev: str, path: str) -> Counter | str:
    data = git_bytes(root, "show", f"{rev}:{path}")
    if data is None:
        return Counter()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "binary"
    if path.endswith(".py"):
        try:
            return python_units(text)
        except SyntaxError as e:
            return f"unparseable ({e.msg})"
    return text_units(text)


def check_move(root: Path, commit: str) -> list[str]:
    before, after, problems = Counter(), Counter(), []
    for status, old, new in changed_files(root, commit):
        if status.startswith("R100") or status.startswith("C100"):
            continue                                             # identical content, new place
        for rev, path, bucket in ((f"{commit}^", old, before), (commit, new, after)):
            if path is None:
                continue
            got = units_for(root, rev, path)
            if isinstance(got, str):
                problems.append(f"{path}: {got} file changed in a move commit")
            else:
                bucket.update(got)
    removed = before - after
    added = after - before
    for label, diff in (("removed but not re-added", removed), ("added but not moved from elsewhere", added)):
        for unit, n in list(diff.items())[:5]:
            first = unit.splitlines()[0][:110]
            problems.append(f"{label} (x{n}): {first}")
        if len(diff) > 5:
            problems.append(f"... and {len(diff) - 5} more {label}")
    return problems


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parents[2]
    base = os.environ.get("GATE_BASE", "main")
    head = git(root, "rev-parse", "HEAD").strip()
    try:
        base_sha = git(root, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
    except subprocess.CalledProcessError:
        print(f"H2: base branch {base!r} not found; set GATE_BASE", file=sys.stderr)
        return 1
    if head == base_sha:
        print("commits: ok (on the base branch)")
        return 0
    merges = git(root, "rev-list", "--merges", f"{base}..HEAD").split()
    commits = git(root, "rev-list", "--reverse", f"{base}..HEAD").split()
    failures = [f"H2 {m[:9]}: merge commits are not allowed on the migration branch" for m in merges]
    for c in commits:
        if c in merges:
            continue
        subject = git(root, "log", "-1", "--format=%s", c).strip()
        if not LABEL.match(subject):
            failures.append(f"H2 {c[:9]} {subject!r}: subject must start with 'move: ' or 'change: '")
            continue
        if subject.startswith("move:"):
            for p in check_move(root, c):
                failures.append(f"H3 {c[:9]} {subject[:60]!r}: {p}")
    if failures:
        print("\n".join(failures))
        print("\nA move commit may only relocate code. Put any other change in a separate 'change:' commit.",
              file=sys.stderr)
        return 1
    print(f"commits: ok ({len(commits)} checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
