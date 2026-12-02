# Migration log: phase 1 (structure)

Branch `restructure`, started 2026-12-02 from `main` at `4468c61`. Spec:
[`repo-structure.md`](repo-structure.md), phase 1 only: the repo matches the target layout and
passes every rule, with behavior unchanged.

Each step appends a section below: what moved where, the commits, anything not done, and any rule
that blocked correct work (rule ID, file, why). The reviewer's findings follow each step.

## Not in phase 1

- CI module paths (`.github/workflows/ci.yml` is protected): a person updates them after phase 1.
- Phase 2 behavior changes: new ledger columns and `settlement_corrections`, runs config and the
  multi-run engine loop, the positions-and-intents strategy contract, C7 type checks, admin commands.

## Steps
