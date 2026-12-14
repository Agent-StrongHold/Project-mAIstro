# Attempt retrospective — #2862 repair round 4

## What I tried
- Read the issue body, ADR-120326-b51e, PROJECT-FIRST-MODULE-MIGRATION-INVENTORY, route-inventory, navigation-coverage, and the #2553/#2554 composition stack before touching anything; confirmed every prior retros' AC1 diagnosis at this head (App.tsx routes, fullNav subsystem rows).
- Implemented the decision-7-ordered repair: (1) contextual Project composition — new `frontend/src/components/ProjectComposition.tsx` rendered by `pages/ProjectHost.tsx`, speaking the existing backend authority (`routes/project_widgets.py`, `routes/composition.py` project block) through the shared `CompositionRenderer`; (2) Project-first nav — AppShell `fullNav` shrunk to Home/Credentials/Settings, canvas manifest nav entry removed, routes kept (no purge), with the machine-checked pair (`tests/e2e/navigation-coverage.spec.ts`, `packages/hive-conductor/docs/route-inventory.md`) reworked in the same commit.
- Updated 7 spec files whose rail transports retired (deep links; SPA-under-test steps via same-document pushState+popstate), rewrote `frontend/e2e/app.spec.ts` nav assertion, added `tests/e2e/project-composition.spec.ts` (3 intercepted cases).
- Validation battery: npm build/lint/keyboard, node --test boundary 5/5, backend composition+contract pytest (104 passed), ruff, typed-client, bee-theme, retirement, a11y, egress, labels, merge-markers, doc-links, suite-inventory, and the CI-exact docker UI harness (`docker-compose.test.yml` + `e2e-port` override): 4 runs; final **269 passed, 0 failed, exit 0**.

## What worked
- Building on the existing #2553/#2554 machinery: backend project-composition routes already existed and were tested; the frontend only needed the host wiring — smallest real change, no second authority.
- The docker harness override `docker-compose.e2e-port.yml` (documented in-file) for this machine's bound 8101.
- Iterating the harness: run → read per-test failures → fix with evidence (see below). The intercepted-test pattern (composition-runtime.spec.ts) made the new spec runnable both locally (vite preview + HIVE_BASE_URL) and in the harness.

## What didn't
- First approach to rail-retired SPA navigation: same-document `pushState`+`PopStateEvent` for test ARRIVALS deterministically stalled the first post-login arrival in the docker harness (two consecutive runs, 60s timeout each, "Target page, context or browser has been closed" after timeout) — a race with the login flow's just-settled router. Fixed by making arrivals fresh `goto` loads (semantics preserved or strengthened) and keeping SPA popstate only for the mid-session unmount-under-test steps.
- Second harness run was SIGTERM'd mid-suite after a chromium death cascade (fast 0ms failures from workspace-a11y onward) — environmental, matches the config header's documented crash class; the next full run went 269/269.
- My first pass over `dag-builder-unmount-cleanup.spec.ts` collapsed a test body via a bad edit block; caught it by re-reading the region and restored the full sequence before committing anything.

## What might work next
- #2274 (or the campaign owner) can now burn the retirement rows: the replacement behavior (Project composition) is merged and proven with browser evidence, the URL-only negative controls exist (`navigation-coverage.spec.ts`), and the ledger rows are the only remaining step to delete the deep-link routes (per migration-inventory rule 2). Do NOT delete routes without burning rows — `check-workspace-retirement.py` will fail.
- After the burn, re-run this battery; AC1's "no page compiled in" end-state then falls out of the route removals.
- Watch one residual risk: the same-document popstate helper relies on BrowserRouter's popstate handling; if react-router changes that behavior, `dag-builder-unmount-cleanup.spec.ts`'s `spaNavigate` needs revisiting (comment in-file says so).
