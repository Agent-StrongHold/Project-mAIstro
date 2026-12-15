## What I tried
- Salvage check first: `git log --oneline -20` / `git diff --stat` — clean tree at exact head d4b76b287a32; implementation + rounds 1–8 intact; nothing to salvage.
- Resolved the incoming "BLOCKED" block: `git fetch origin develop` → origin/develop 09ad85d61ee = merge-base(HEAD, origin/develop), base is ancestor — branch current with develop, so not a sync conflict; the block is AC1's dependency gate.
- Re-executed the full in-lane battery at this head: ruff check/format (clean, 8026 files); CI-exact vulture (1195→1195, unclassified 0); pytest test_shell_package_contract+test_degraded_mode_surface (14 passed); node --test tests/ci/shell-boundary.test.cjs (5/5); check-workspace-retirement.py (89 entries/78 importers); check-frontend-no-bee-theme.py, check-merge-markers.py (OK); frontend `npm run build` (green).
- Fresh DoD negative probe: created `src/BoundaryProbeR9.tsx` re-exporting canvas DesignStudio → build exit 1 `core.shell boundary violation (issue #2862)`; removed in same command, tree clean.
- `npx playwright e2e/package-mount-report.spec.ts` fresh: 3/3. Reconfirmed `AppShell.tsx:39-47` fullNav = Home/Credentials/Settings (decision-1) and `App.tsx:199-277` deep-link-only subsystem routes.
- Evaluated every candidate in-lane AC1 repair against ADR-120326-b51e + open dependency states; rejected all five with recorded reasons in `2862-REPAIR-ROUND9.md` (route deletion → #2274 authority; manifest re-pointing → duplicates #2552; stateless extraction → explicitly not acceptance; alias-gate hardening → unreachable hole; ledger amendment → vulture passes exactly).
- Documented: new `2862-REPAIR-ROUND9.md`; appended round-9 section to `docs/testing/inventory-notes/2862-core-shell-boundary.md`; replaced this retrospective.

## What worked
- All in-lane gates green, freshly executed: 14 backend contract tests, 5/5 boundary tests, 3/3 browser mount tests, build green, retirement/branding/vulture exact.
- DoD mechanism proven again by a real failing build naming the violating shell file — the boundary is a build error when violated.
- Dependency gate made precise: fragment→owner map (worksurface scope → #2861/#2863/#2864; worksurface tabs → #2553; module registry → #2552; composition runtime → #2554; route burn → #2274 — all OPEN at snapshot 2026-12-15T00:52Z; issue declares "Depends on #2861, #2551, #2274").

## What didn't
- AC1 end-state stays unmet and was reconfirmed by evidence, not assumption: the same `npm run build` still emits Goals 10.38 kB, Backlog 22.75 kB, DagRuns 9.82 kB, DagBuilder 20.89 kB + ~12 more subsystem chunks; `App.tsx:30-53` still lazy-imports ~22 subsystem pages.
- No in-lane repair exists that does not duplicate another open issue's authority — rounds 6–8's NEEDS-REPAIR verdicts had no nameable repair either; repeating that verdict would be inaccurate.
- Hosted CI rollup for PR #2881 not observable from this lane (snapshot showed runs in progress); live multi-service deployment and exhaustive deployment-copy audit remain UNVERIFIED.

## What might work next
- Land #2861/#2863/#2864 (pattern picker, import/export, widget registry), #2553 (worksurface tabs), #2552/#2554 (module registry + persistent composition runtime), then #2274 route burn — after which this lane closes AC1 by burning rows per decision 7 with replacement proof.
- If AC1 should close earlier, an owner decision must re-scope #2862 (split the in-lane host/shell boundary work from the worksurface/burn scope) — that is an issue-authority change, not an in-lane repair.
- Re-run hosted CI after any actual product change; this round deliberately made none (only docs/handoff).
