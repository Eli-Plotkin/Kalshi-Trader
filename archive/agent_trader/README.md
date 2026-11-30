Moved here from `docs/architecture.md` when the package was archived (2026-11-29). Paths below
refer to the package's old location at the repo root.

# `agent_trader/` (archived)

> **Status: frozen at `v0-frozen`, not the active architecture.** This
> section is kept for reference. The pipeline described below ran
> end-to-end and wrote decision rows to a SQLite chain log, but it was
> paused before meaningful forward paper trading, and before most of the
> self-improvement machinery in this design (Phases 2–4 below) was ever
> built. See the root `README.md` for current status. Do not read this
> section as a description of what runs today.

### Thesis

An LLM agent that trades prediction markets, grades itself against reality,
and proposes its own improvements — where every improvement is measured on
real past decisions before it ships, not just argued for by another LLM.
The design goal was "measured prompt evolution over a replayable history":
an LLM suggests prompt changes, but code replays them against stored past
decisions and scores them before anything ships.

### Per-cycle pipeline

Five LLM calls per market, escalating in cost as evidence accumulates
(`agent_trader/orchestrator.py`):

| Stage | Model | Job |
|---|---|---|
| Triage | Haiku | Reject most markets cheaply |
| Research Plan | Sonnet | What questions matter? |
| Decision Framework | Sonnet | What criteria define a buy? |
| Research | Sonnet + web | Gather evidence |
| Decision | Opus | Final call with a self-predicted `expected_outcome` |

Each call's full input/output was logged to a `chain_log` SQLite table
(`agent_trader/runtime.py`) with prompt version IDs, so a loss could in
principle be attributed to wrong research, wrong framework, or wrong
judgment. `agent_trader/scheduler.py` ran this as an APScheduler job every
30 minutes, plus a daily reflection job, with a killswitch
(`runtime.Killswitch`) tracking consecutive API errors and malformed LLM
responses.

### Design beyond the base cycle (mostly unbuilt)

The fuller design called for: a paper-trading simulator wrapping the real
Kalshi client (`PaperKalshiClient`) so fills could be measured without real
money; a Phase 2 evaluation loop that would replay candidate prompts
against a held-out set of graded historical decisions and auto-promote
winners in paper mode; a Phase 2.5 per-stage model bake-off; Phase 3
retrieval-based memory over past graded decisions; and Phase 4
meta-reflection proposing structural changes. Of these, only the base
5-stage cycle and the chain-log dataset were actually implemented and run.
The paper simulator, the evaluation/auto-promotion loop, and the later
phases were designed in detail but not built before the project was
paused — `sportsbook_sourced/` is the design's rebuttal-by-experience: the
follow-up project deliberately moved probability estimation and sizing out
of the LLM and into code.

### Why it was paused

The retrospective conclusion (echoed in `sportsbook_sourced/CLAUDE.md`) was
roughly: no edge in liquid markets without an information advantage, maybe
an edge in narrow niches. Rather than keep iterating on the LLM-judgment
approach, the project pivoted to `sportsbook_sourced/`'s
deterministic-pricing model. `agent_trader/` remains in the repo as
reference code and is not scheduled for further development.
