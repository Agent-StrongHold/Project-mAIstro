# Attempt retrospective — #2862 core.host / core.shell split

## What I tried
- Read issue #2862, epic #2860, #2671, M3-E-EXTRACTION-INVENTORY, WORKSPACE-CUTOVER-PLAN P0.6, retirement map + gate.
- git mv'd DesignStudio, DeckBuilder, FixedPage editors + canvas lib (deckSanitizer, visualArtifactRenderer, designLoop, designLoopHost, deckTemplates) from shell `src/pages|lib` to `src/packages/canvas/`.
- New: `src/packages/manifest.json`, `src/packageRegistry.ts` (typed contract + literal lazy loaders), `lib/packageMounts.ts` (projects /health optional_routers), `components/PackageMountGate` (RequiresPackage.tsx), `components/AppShellSkeleton.tsx`, `frontend/scripts/check-shell-boundary.mjs` (build gate), `tests/ci/shell-boundary.test.cjs` (node:test, wired into ci.yml), backend `test_shell_package_contract.py` (+5), frontend e2e `package-mount-report.spec.ts` (3 cases, own Vite server).
- ESLint no-restricted-imports block + build/lint wiring in package.json; manifest-driven nav in AppShell; branding sweep (mAIstro's Workshop / Workshop Agent: index.html, AppShell, Setup, Login, Onboarding, Docs, FastAPI title, first_run.py default, ~20 spec assertions).
- Ledger reconciliation: repointed 2 KEEP rows in quality/workspace-retirement.json (no disposition change, no grant); documented in WORKSPACE-RETIREMENT-DELETE-MAP.md; updated Dockerfile.playwright COPY allowlist, check-frontend-accessibility reviewed-sink path, design-loop host contract suites, security boundary docs, e2e spec paths.

## What worked
- Boundary gate proven both ways: `node --test tests/ci/shell-boundary.test.cjs` 5/5; violation fixture exits 1; `npm run build` runs it first (DoD: build error).
- `npm run build` green (tsc ×2 + gate + vite); DesignStudio (78.7 kB) / DeckBuilder (31.5 kB) ship as separate lazy chunks — not compiled into the shell bundle.
- Full backend suite: `uv run pytest packages/hive-conductor/backend/tests -q` → **5430 passed, 124 skipped, 0 failed**.
- e2e runtime proof: `package-mount-report.spec.ts` **3 passed** (unmounted → "Requires package Canvas & Design Studio" + host reason + zero design-API calls; /decks same gate; mounted → page renders). It caught a real react-router bug (component child of `<Routes>`).
- Gates CI-exact: check-workspace-retirement OK (89 entries), check-suite-inventory ok (21 suites, after `uv sync --locked --extra dev` + bootstrap extra for mypy), check-frontend-accessibility, check-frontend-no-bee-theme, playwright harness import closure (2 passed), verify-monorepo-layout, check-backlog-consistency, ruff check/format (7969 files), mypy --strict maistro-core (917 files), npm lint (93 baseline groups, counts unchanged — only paths renamed).

## What didn't
- Driver-provided check-*.log files did not exist (prior attempt 3e1406b died on 429 with `checks: []`), so all validation ran here.
- The worktree carried an uncommitted inherited `ATTEMPT-RETRO.md` from the L2828/PR #2835 lane (the stale retrospective the dispatch digest quoted). It is preserved in git history (commit 8402b58a4f) and replaced per the retro contract; no other prior work existed.
- The stale retrospective quoted in the dispatch digest (PR #2835, fleet comms, AC-5/AC-6) belongs to a different issue lineage — ignored per snapshot discipline.
- Hit 4 self-inflicted failures and fixed them: eslint.config.js brace loss on edit; JS apostrophe-quoting in spec selectors; "hive" word in my own AppShell comment tripping the bee-theme gate; ledger asset-path mismatches after the move (all resolved above).

## What might work next
- Hosted CI re-run needed for the docker e2e harness jobs (e2e-ui compose specs were path-updated but not executed locally).
- Remaining shell scope stays with epic siblings: pattern picker, import/export, widget registry as product surfaces (#2861 protocols, #2863 catalog, #2864 commerce); further page migrations (Missions/DagBuilder/Schedules…) follow the same manifest pattern — each needs a manifest entry + route removal + spec path updates.
- The `conductor_name` Python identifier/setting key is intentionally kept (API contract); a later issue may rename it with an OpenAPI regen + migration.
- accessibility-baseline.json keys were renamed for moved files (counts identical); the ratchet should shrink as a11y debt is fixed page-by-page.
