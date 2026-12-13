# Attempt retrospective — #2862 core.host / core.shell split (develop-sync round)

## What I tried
- Resolved the preserved origin/develop sync (16 commits: #2820 canvas receipts, #2822 workspace-lock move authority, #2818 admission replay, #2834 pack lanes, dep bumps) — the only overlaps with this branch were this file and the one-line `@vitejs/plugin-react` bump, auto-merged.
- Verification round at 70ceaf8f00: verified ACs against production behavior; ran the full battery (ruff, mypy 10-pkg argv, suite inventory, retirement ledger, a11y, bee-theme, doc-links, typed-client, promotion-surface, reachability, backlog, layout, npm build/lint, node --test, backend suite 5430 passed / 124 skipped, package-mount e2e 3/3, docker-compose e2e 266 passed / 0 failed).

## What worked
- The split's core claims all reproduced: build gate fails live on a probe import (exit 1, named violation) and passes clean; DesignStudio (78.7 kB) / DeckBuilder (31.5 kB) ship as separate lazy chunks; package-mount e2e 3/3; backend shell↔host contract suites pass.
- Docker e2e re-run after repairs: **266 passed, 0 failed, exit 0** — the hosted-CI residual from all three prior retros is closed.
- Typed-client ledger banked via the gate's own `--write-baseline`: 67→46 hand-typed, 14→13 raw_fetch, zero additions, no grant — a pure shrink.

## What didn't
- Combining pytest roots in one invocation (maistro-core + hive-conductor) hits a pre-existing `config` module-name collision (reproduced at base 716bdc32bf; per-package runs pass) — scoped runs are mandatory.
- First docker e2e run failed on `0.0.0.0:8101: address already in use` (rootlesskit) — needed a compose ports override.

## What might work next
- Re-run the post-merge validation battery at the merge head to confirm develop's canvas/factory changes did not regress the split.
- `conductor_name` identifier/setting key intentionally kept (API contract); rename later via OpenAPI regen. Remaining shell scope stays with epic siblings #2861/#2863/#2864.

## Historical appendix
- Lane L2826 round (develop tip f5bf1e6b1d): reproduced execution after sandbox spawn refusal in `packages/maistro-core/tests/factory/test_pack_lanes.py`; in `pack_lanes.py`, cancel the created Run on spawn refusal and refuse dispatch without an active sandbox (CREATED → CANCELLED, direct canonical transition). `uv run pytest packages/maistro-core/tests/factory -x -q`: 101 passed. `rg 'PackLane\(' packages` production-side: no matches — no production runner bound to a sandbox yet.
- Lane L2828 prior round: recorded in REPAIR-2828-NOTES.md and git history (d9f8fc5cb4: ATTEMPT-RETRO.md).
