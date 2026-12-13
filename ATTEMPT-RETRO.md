# Attempt retrospective — #2862 core.host / core.shell split (develop-sync + post-merge verification round)

## What I tried
- Resolved the preserved origin/develop sync (16 commits) — only overlaps were this file and the `@vitejs/plugin-react` 6.3.1 bump; merged as f013ed1d2e with both retros preserved (L2826 round in the appendix).
- Re-verified every AC at the merge head against production behavior, myself (no driver check-*.log files existed): boundary gate live probe (shell→package import ⇒ exit 1 with named violation, clean ⇒ exit 0, tree restored); `npm run build` (gate + tsc + vite; DesignStudio 78.69 kB / DeckBuilder 31.48 kB as separate lazy chunks); `npm run lint`; `node --test tests/ci/shell-boundary.test.cjs` 5/5; `uv sync --locked --all-extras` then CI-exact gates: ruff check/format, mypy --strict core (918 files), suite inventory 21/21, retirement ledger 89 entries, typed-client (13 raw_fetch/46 hand-typed, none new), doc-links, promotion-surface, reachability, backlog, layout, a11y, bee-theme; backend `pytest packages/hive-conductor/backend/tests` 5430 passed/124 skipped (8:58); Playwright package-mount e2e 3/3.

## What worked
- Post-merge, nothing regressed: every gate that passed at 70ceaf8f00 passed again at f013ed1d2e; the backend suite count is identical, and the package-mount e2e passes against the bumped vite toolchain.
- AC evidence chain is complete: AC-1 host = backend `main.py` `_include_optional_router` (app.state.optional_routers reporting, degraded events, routes.design/canvas mounting) + shell nav from manifest; AC-2 moves verified (old `src/pages` paths gone, `src/packages/canvas/` holds the UI, live build-error probe); AC-3 `/health` projection → `Requires package {label}` gate, e2e 3/3; AC-4 bee/hive gate OK + "mAIstro's Workshop"/Workshop Agent copy; AC-5 ledger reconciliation section in WORKSPACE-RETIREMENT-DELETE-MAP.md + single mount authority (no duplicated route/store/auth).

## What didn't
- First mypy run failed on `maistro_bootstrap.cli import-not-found` — an env gap (I had `--extra dev`; CI's quality-mypy uses `--all-extras`), not a code defect; resolved by env parity, no edits.
- `git diff --check` flags a pre-existing blank-line-at-EOF in develop's `2826-validation.md` — cosmetic, another lane's commit, no gate covers it; left untouched.
- Full docker-compose e2e (266 cases) not re-run post-merge; it was 266/0 at 70ceaf8f00 and the merge's only frontend delta is the vite plugin patch bump, re-proven via build/lint/e2e.

## What might work next
- Hosted CI re-run for runner-environment parity; every job this branch touches is proven locally at the merge head.
- Remaining shell scope (pattern picker, import/export, widget registry as product surfaces) stays with epic siblings #2861/#2863/#2864, as the inventory note records.
- `conductor_name` identifier/setting key intentionally kept (API contract); rename later via OpenAPI regen.

## Historical appendix
- Lane L2826 round (develop tip f5bf1e6b1d): pack-lane spawn-refusal repair in `pack_lanes.py` (CREATED → CANCELLED, refuse dispatch without sandbox); factory suite 101 passed; no production `PackLane(` runner exists yet.
- Lane L2828 prior round: REPAIR-2828-NOTES.md and git history (d9f8fc5cb4).
