"""Rule checks that import-linter cannot express (docs/repo-structure.md, sections A to E).

Reads every Python file under src/trader/ (and tests/ for the repo-wide rules), parses it, and
reports every violation with its rule ID. Exit status 0 means no violations.

Protected file: agents cannot edit it. There is deliberately no way to skip a line or a file.

Usage: python scripts/gates/check_rules.py [repo_root]
"""
from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

PACKAGES = ("core", "kalshi", "strategies", "ledger", "engine", "dashboard", "discovery")
APPS = {"engine", "dashboard", "discovery"}
PURE = {"core", "strategies"}

# B1/B2: the only standard-library modules core and strategies may import (non-test files).
PURE_STDLIB = {
    "__future__", "abc", "bisect", "collections", "copy", "dataclasses", "datetime", "decimal",
    "enum", "fractions", "functools", "hashlib", "heapq", "itertools", "json", "math", "numbers",
    "operator", "re", "statistics", "string", "types", "typing", "zoneinfo",
}

# B: third-party libraries each package may import. Tests may also use pytest.
THIRD_PARTY = {
    "core": set(),
    "strategies": {"numpy"},
    "kalshi": {"requests", "urllib3", "cryptography"},
    "ledger": {"boto3", "botocore"},
    "engine": {"apscheduler", "requests", "urllib3", "cryptography", "dotenv"},
    "dashboard": {"streamlit", "pandas", "dotenv"},
    "discovery": {"pandas", "numpy", "requests", "matplotlib", "dotenv"},
}
TEST_ONLY_THIRD_PARTY = {"pytest"}

LEGACY = {"nba_trading", "kalshi", "misprice_discovery", "sportsbook_sourced", "strategy_config"}
BANNED_EVERYWHERE = {"importlib", "runpy", "pkgutil"}           # E1
SQL_MODULES = {"sqlite3"}                                       # B8: ledger only

NUMPY_BANNED_ATTRS = {                                          # C6
    "random", "load", "save", "savez", "savez_compressed", "loadtxt", "savetxt", "genfromtxt",
    "fromfile", "tofile", "memmap", "fromregex", "DataSource",
}
CLOCK_ATTRS = {"now", "utcnow", "today"}                        # C2
ENV_NAMES = {"getenv", "environ", "load_dotenv", "dotenv_values", "find_dotenv"}  # D1/D2


@dataclass(frozen=True)
class Violation:
    rule: str
    path: Path
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule} {self.message}"


def is_test_file(rel: Path) -> bool:
    return "tests" in rel.parts or rel.name.startswith("test_") or rel.name == "conftest.py"


def module_name(rel_to_src: Path) -> str:
    parts = list(rel_to_src.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def unit_of(module: str) -> tuple[str, str] | None:
    """Map a trader.* module to (package, unit). Units split kalshi and ledger into their parts
    and each strategy into its own unit. Returns None for the trader root itself."""
    parts = module.split(".")
    if parts[0] != "trader" or len(parts) < 2:
        return None
    pkg = parts[1]
    if pkg in ("kalshi", "ledger", "strategies") and len(parts) >= 3:
        return pkg, f"{pkg}.{parts[2]}"
    return pkg, pkg


def allowed_direct(src_pkg: str, src_unit: str, tgt_pkg: str, tgt_unit: str) -> bool:
    """Section A, direct imports. Same-package imports are allowed, except between strategies."""
    if src_pkg == tgt_pkg:
        if src_pkg == "strategies":
            return src_unit == tgt_unit or tgt_unit == "strategies"
        return True
    if src_pkg == "engine":
        return tgt_pkg in {"core", "kalshi", "strategies", "ledger"}
    if src_pkg == "dashboard":
        return tgt_pkg == "core" or (tgt_pkg == "ledger" and tgt_unit != "ledger.write")
    if src_pkg == "discovery":
        return tgt_pkg in {"core", "strategies"} or tgt_unit == "kalshi.read"
    return tgt_pkg == "core"                                    # core has no package of its own to add


def resolve(node: ast.ImportFrom, current: str, is_pkg: bool) -> str:
    if node.level == 0:
        return node.module or ""
    base = current.split(".")
    if not is_pkg:
        base = base[:-1]
    base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
    return ".".join(base + ([node.module] if node.module else []))


def imported_modules(tree: ast.AST, current: str, is_pkg: bool):
    """Yield (lineno, absolute module, names imported from it)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name, ()
        elif isinstance(node, ast.ImportFrom):
            mod = resolve(node, current, is_pkg)
            yield node.lineno, mod, tuple(a.name for a in node.names)


def numpy_aliases(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "numpy" or a.name.startswith("numpy."):
                    names.add(a.asname or a.name.split(".")[0])
    return names


def attr_chain(node: ast.AST) -> list[str]:
    chain = []
    while isinstance(node, ast.Attribute):
        chain.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        chain.append(node.id)
    return list(reversed(chain))


def is_env_access(node: ast.AST) -> bool:
    if isinstance(node, ast.Name) and node.id in ENV_NAMES:
        return True
    if isinstance(node, ast.Attribute) and node.attr in ENV_NAMES:
        return True
    return False


def module_level_env(tree: ast.Module):
    """D2: env access that runs at import time (not inside a function or lambda body)."""
    found = []

    def visit(node: ast.AST, inside: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in node.decorator_list:
                visit(d, inside)
            for d in node.args.defaults + [x for x in node.args.kw_defaults if x is not None]:
                visit(d, inside)
            for stmt in node.body:
                visit(stmt, True)
            return
        if isinstance(node, ast.Lambda):
            for d in node.args.defaults:
                visit(d, inside)
            visit(node.body, True)
            return
        if not inside and is_env_access(node):
            found.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            visit(child, inside)

    visit(tree, False)
    return found


def check_file(path: Path, root: Path, out: list[Violation]) -> None:
    src = root / "src"
    rel = path.relative_to(root)
    in_src = rel.parts[0] == "src"
    test = is_test_file(rel)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(rel))
    except SyntaxError as e:
        out.append(Violation("PARSE", rel, e.lineno or 0, f"cannot parse: {e.msg}"))
        return

    def bad(rule: str, line: int, msg: str) -> None:
        out.append(Violation(rule, rel, line, msg))

    current = module_name(path.relative_to(src)) if in_src else ""
    is_pkg = path.name == "__init__.py"
    me = unit_of(current) if in_src else None
    pkg = me[0] if me else None

    # E1: sys.path edits and __import__, everywhere.
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and attr_chain(node)[-2:] == ["sys", "path"]:
            bad("E1", node.lineno, "touches sys.path")
        if isinstance(node, ast.Name) and node.id == "__import__":
            bad("E1", node.lineno, "uses __import__")

    for line, mod, names in imported_modules(tree, current, is_pkg):
        top = mod.split(".")[0]
        if top in BANNED_EVERYWHERE:
            bad("E1", line, f"imports {top} (dynamic imports are banned)")
        if top == "sys" and "path" in names:
            bad("E1", line, "imports sys.path")
        if top == "archive":
            bad("E2", line, "imports archive")
        if top == "tests" and in_src:
            bad("F2", line, "imports tests/")
        if not in_src or pkg is None:
            continue
        if top == "trader":
            tgt = unit_of(mod)
            if tgt is None:
                # `from trader import x` names a package; check each name as its own target.
                for n in names or ("",):
                    sub = unit_of(f"trader.{n}") if n else None
                    if sub is None:
                        bad("A", line, "imports the trader root package")
                    elif not allowed_direct(pkg, me[1], *sub):
                        bad("A", line, f"{me[1]} may not import {sub[1]}")
                continue
            if tgt[0] not in PACKAGES:
                bad("E4", line, f"imports unknown package trader.{tgt[0]}")
            elif not allowed_direct(pkg, me[1], *tgt):
                bad("A", line, f"{me[1]} may not import {tgt[1]}")
            continue
        if top in LEGACY:
            bad("A", line, f"imports the old package {top}; new code never imports old code")
            continue
        if top in sys.stdlib_module_names:
            if top in SQL_MODULES and pkg != "ledger" and not test:
                bad("B8", line, f"imports {top}; only ledger talks to the database")
            if pkg in PURE and not test and top not in PURE_STDLIB:
                bad("B1" if pkg == "core" else "B2", line,
                    f"imports {top}, which is not on the pure standard-library list")
            continue
        allowed = THIRD_PARTY[pkg] | (TEST_ONLY_THIRD_PARTY if test else set())
        if top not in allowed:
            bad("B", line, f"{pkg} may not import third-party library {top}")
        if top == "numpy" and pkg in PURE:
            if any(n in NUMPY_BANNED_ATTRS for n in names) or any(
                    p in NUMPY_BANNED_ATTRS for p in mod.split(".")[1:]):
                bad("C6", line, "imports a numpy file or randomness function")

    if not in_src or pkg is None:
        return

    # C: purity of core and strategies (non-test files).
    if pkg in PURE and not test:
        np_names = numpy_aliases(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id == "open":
                    bad("C1", node.lineno, "calls open()")
                if isinstance(f, ast.Name) and f.id == "print":
                    bad("C5", node.lineno, "calls print()")
                if isinstance(f, ast.Attribute) and f.attr in CLOCK_ATTRS:
                    bad("C2", node.lineno, f"reads the clock ({f.attr}); take `now` as an input")
                if isinstance(f, ast.Attribute) and f.attr == "tofile":
                    bad("C6", node.lineno, "writes a file (tofile)")
            if isinstance(node, ast.Attribute):
                chain = attr_chain(node)
                if chain and chain[0] in np_names and any(p in NUMPY_BANNED_ATTRS for p in chain[1:]):
                    bad("C6", node.lineno, f"uses {'.'.join(chain)}")

    # D1: only apps read the environment.
    if pkg not in APPS and not test:
        for node in ast.walk(tree):
            if is_env_access(node):
                bad("D1", node.lineno, "reads the environment; only engine, dashboard and discovery may")

    # D2: nothing reads settings at import time.
    if not test:
        for line in module_level_env(tree):
            bad("D2", line, "reads the environment at import time; read it inside a function")


def check_layout(root: Path, out: list[Violation]) -> None:
    """E4: only the known packages exist; nothing but __init__.py sits at the trader root."""
    base = root / "src" / "trader"
    if not base.is_dir():
        out.append(Violation("E4", Path("src/trader"), 0, "missing"))
        return
    for child in sorted(base.iterdir()):
        rel = child.relative_to(root)
        if child.name in ("__init__.py", "__pycache__"):
            continue
        if child.is_dir():
            if child.name not in PACKAGES:
                out.append(Violation("E4", rel, 0, "unknown package; add its rules before creating it"))
        elif child.suffix == ".py":
            out.append(Violation("E4", rel, 0, "module at the trader root; put it in a package"))
    for name in PACKAGES:
        if not (base / name / "__init__.py").is_file():
            out.append(Violation("E4", Path(f"src/trader/{name}"), 0, "package missing"))


def check_importlinter_config(root: Path, out: list[Violation]) -> None:
    """E3: no exception mechanism in .importlinter."""
    cfg = root / ".importlinter"
    if not cfg.is_file():
        out.append(Violation("E3", Path(".importlinter"), 0, "missing"))
        return
    for i, line in enumerate(cfg.read_text(encoding="utf-8").splitlines(), 1):
        text = line.split("#", 1)[0].strip().lower()
        for key in ("ignore_imports", "allow_indirect_imports", "unmatched_ignore_imports_alerting"):
            if text.startswith(key):
                out.append(Violation("E3", Path(".importlinter"), i, f"{key} is not allowed"))


def run(root: Path) -> list[Violation]:
    out: list[Violation] = []
    check_layout(root, out)
    check_importlinter_config(root, out)
    for top in ("src", "tests"):
        base = root / top
        if base.is_dir():
            for path in sorted(base.rglob("*.py")):
                if "__pycache__" not in path.parts:
                    check_file(path, root, out)
    return out


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parents[2]
    violations = run(root)
    for v in violations:
        print(v)
    if violations:
        print(f"\n{len(violations)} rule violation(s). Rules: docs/repo-structure.md", file=sys.stderr)
        return 1
    print("rules: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
