# Working in this repo

Kalshi-Trader finds and trades edges in Kalshi sports markets. Real money is involved, so the repo
is built to be trusted without line-by-line review: packages have fixed jobs, and automated gates
reject code that crosses the lines between them.

**The source of truth is [`docs/repo-structure.md`](docs/repo-structure.md).** Read it before
changing code. It defines the layout, what each package may import, and every rule by ID.

## Done means `make check` passes

Run `make check` before you call any work finished. It runs the dependency rules, our rule
checks, the full test suite, the test-count floor and the commit checks. `make imports` is the fast
subset; a hook runs it after every Python edit you make and tells you about violations at once.

Never report something as done, working or passing without having seen `make check` pass.

## Rules you cannot change

These files are protected; hooks block edits to them: `.importlinter`, `Makefile`,
`pyproject.toml`, `scripts/gates/`, `.claude/`, `.github/workflows/`, `.git/`, `CLAUDE.md` and
`docs/repo-structure.md`.

If a rule seems to block correct work, do not look for a way around it. Stop that piece of work,
write down the rule ID, the file and why in `docs/migration-log.md`, and move on to work that does
not depend on it. A person decides whether the rule changes.

Do not make a failing check pass by weakening it: no deleting, skipping or loosening tests, no
`xfail`, no special cases that exist only to satisfy a check. Tests may move with their code.

## Commits

- On the `restructure` branch, every subject starts with `move: ` or `change: `.
- A `move:` commit only relocates code: files move and import lines change, nothing else. The
  commit gate compares the code before and after and rejects anything more.
- Behavior changes, renames and refactors go in `change:` commits, kept small and single-purpose.
- Never push, merge, rebase, force, skip hooks or change git config.

## Never

- Read `.env`, key files or `data/`, or use real Kalshi credentials. Nothing you do needs them.
- Commit real strategy parameters, band values or results. This repo is public; examples use
  placeholder values.
- Install packages or use the network.
