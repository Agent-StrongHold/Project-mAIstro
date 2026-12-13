# Attempt retrospective — #2862 core.host / core.shell split (verification + repair round)

## What I tried
- Read the issue, dispatch context (no driver check-*.log files existed — again), prior retro, and the 3 committed branch commits (diff vs 716bdc32bf).
- Verified ACs against production behavior: read manifest/packageRegistry/packageMounts/PackageMountGate/App.tsx wiring; boundary gate + `tests/ci/shell-boundary.test.cjs`; ran the full battery: ruff, mypy (10-pkg argv, 1037 files), suite inventory, retirement ledger, a11y, bee-theme, doc-links, typed-client, promotion-surface, reachability, backlog, layout, npm build/lint, node --test (5/5), backend suite 5430 passed / 124 skipped, frontend e2e package-mount 3/3.
- Ran the docker-compose e2e UI harness locally for the first time (CI-exact compose invocation; host-port remapped via a /tmp override because the rootless docker daemon held 8101).
- Repaired what actually failed: typed-client ratchet (22 stale rows + 3 new identities), doc-links (2 moved-path links), visual-artifact-boundary.spec.ts paths, app-shell-loading.spec.ts CSS apostrophe quoting, lib/debug.ts module-scope `import.meta.env.DEV` crash under plain esbuild (deck harness blank page).

## What worked
- The split's core claims all reproduced: build gate fails live on a probe import (exit 1, named violation) and passes clean; DesignStudio (78.7 kB) / DeckBuilder (31.5 kB) ship as separate lazy chunks; package-mount e2e 3/3; backend shell↔host contract suites pass.
- Docker e2e re-run after repairs: **266 passed, 0 failed, exit 0** (was 253/5/1) — the hosted-CI residual from all three prior retros is closed.
- Typed-client ledger banked via the gate's own `--write-baseline`: 67→46 hand-typed, 14→13 raw_fetch, zero additions, no grant — a pure shrink, per the gate's "a fixed entry must be deleted" contract.
- Moving the two new types to `lib/` follows documented precedent (chatUi.ts: "Under `lib/` for the typed-client ratchet").

## What didn't
- Combining pytest roots in one invocation (maistro-core + hive-conductor) hits a pre-existing `config` module-name collision (reproduced at base 716bdc32bf; per-package runs pass) — scoped runs are mandatory.
- My first PackageMountGateProps import used a multi-line `import { type X }` — the typed-client scan flags any line starting with `type`, including import members; single-line import form is required.
- First docker e2e run failed on `0.0.0.0:8101: address already in use` (rootlesskit, not a container) — needed the compose ports override.

## What might work next
- Merge origin/develop (15 commits ahead; only overlapping paths: this ATTEMPT-RETRO.md and a one-line @vitejs/plugin-react bump — no conflict expected).
- Hosted CI re-run still worthwhile for runner-environment parity, but every job this branch touches is now proven locally.
- `conductor_name` identifier/setting key intentionally kept (API contract); rename later via OpenAPI regen. Remaining shell scope stays with epic siblings #2861/#2863/#2864.
