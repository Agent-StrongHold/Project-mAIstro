# Issue #2862 — bounded repair round 9

## Frozen scope and starting state
- Only issue #2862; starting HEAD d4b76b287a32 (exact expected head); develop base 09ad85d61ee5.
- `git log --oneline -20` / `git diff --stat`: clean tree, implementation + rounds 1–8 commits present; nothing to salvage.
- No check-*.log files in this job directory. The round-8 verify-phase driver logs (job afb003c3…) show check-0..7 all returncode 0; every deterministic check was re-executed locally this round anyway (below).
- Previous block resolved as a *characterized dependency gate*: `git fetch origin develop` → origin/develop = 09ad85d61ee = merge-base(HEAD, origin/develop); base is an ancestor of HEAD. Not a sync conflict — the branch is current with develop. The block is AC1's dependency gate (disposition below).
- Snapshot: re-verify every in-lane criterion with executed commands; evaluate each candidate in-lane AC1 repair against ADR-120326-b51e and the open dependency states; no route/store/ledger/authority edits without gate evidence.

## Executed evidence (all at HEAD d4b76b287a, this round)
- `uv run ruff check .` / `uv run ruff format --check .`: clean (8026 files formatted).
- CI-exact vulture gate: `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → 1195 reviewed identities → 1195 findings, unclassified 0, never_allowlist 0. Green; no ledger amendment justified.
- `uv run pytest packages/hive-conductor/backend/tests/test_shell_package_contract.py packages/hive-conductor/backend/tests/test_degraded_mode_surface.py -x -q`: **14 passed**.
- `node --test tests/ci/shell-boundary.test.cjs`: **5/5** (static + dynamic forbidden-import negative fixtures).
- `uv run python scripts/check-workspace-retirement.py`: **89 entries match, 78 tolerated importers**. `check-frontend-no-bee-theme.py`: OK. `check-merge-markers.py`: ok.
- `npm run build` (packages/hive-conductor/frontend): green; boundary gate first in the chain (`package.json` build script).
- **DoD negative probe (fresh):** new `src/BoundaryProbeR9.tsx` re-exporting canvas DesignStudio → `npm run build` exit 1, `core.shell boundary violation (issue #2862): shell code imports package UI.` Probe removed in the same command; tree clean.
- `npx playwright test e2e/package-mount-report.spec.ts`: **3/3** (unmounted router → honest "Requires package" state with zero design-API calls; `/decks` gates the same; mounted → contributed page renders).
- `AppShell.tsx:39-47` `fullNav` = Home / Credentials / Settings only (decision-1 compliant); subsystem destinations are deep-link routes with no permanent nav row (`App.tsx:199-277`).

## AC1 gap, freshly reconfirmed
The same build still emits subsystem page chunks: Goals 10.38 kB, Backlog 22.75 kB, DagRuns 9.82 kB, DagBuilder 20.89 kB, plus Approvals, Containers, WorkItems, Quotas, Memory, AuditLog, Schedules, Attention, Chat, KnowledgeBase, RSI, Missions, CLI, Capabilities, Docs. They are deep-link-only (no permanent nav) but still compile into the deployed artifact.

## Candidate repairs evaluated — all rejected with recorded reasons
1. **Route/page deletion to shrink the build** — ADR-120326-b51e decision 7 is deletion-last; contextual replacements (PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md rows) are not all landed; coordinated delete is open #2274's authority. Matches the 3/3 retro rule "do not purge routes speculatively".
2. **Re-pointing subsystem pages into package-manifest contributions** — the manifest/packageRegistry contract is for mounted backend *packages* (`requires_routers`); Goals/Backlog/etc. are first-party modules whose canonical end-state is contextual Project hosts, not packages. Would misrepresent them and duplicate open #2552's module-registry authority.
3. **More stateless presentation extraction** (GoalRunInspector-style) — sanctioned by M3-E-EXTRACTION-INVENTORY.md as additive-only and explicitly "not acceptance"; cannot change the compile-in state.
4. **Boundary-gate alias/computed-specifier hardening** — no tsconfig `paths` or Vite aliases exist, and Vite cannot bundle an unresolvable computed dynamic import into the shell, so the noted hole is unreachable today; hardening would be a guessed finding, not evidence.
5. **Ledger amendment** — the vulture gate passes exactly; the exact-debt-ledger exception applies only to an explicitly failing CI-repair round.

## Dependency → acceptance-fragment map (dispatch snapshot 2026-12-15T00:52Z, all OPEN)
| Unmet fragment | Owner (open) |
|---|---|
| Pattern picker, import/export, widget registry, composition-runtime product scope | #2861 (+ #2863 catalog, #2864 commerce) |
| Worksurface tabs | #2553 |
| Module registry / registered module actions for contextual replacements | #2552 |
| Persistent shared composition runtime | #2554 |
| Route/page burn (legacy chunk deletion) | #2274 |

Issue body declares "Depends on #2861, #2551, #2274" — all three open in the snapshot.

## Acceptance disposition
1. **AC1 — in-lane portion PROVEN, end-state BLOCKED.** Host owns mounting/optional-router reporting/degraded startup (14 passing contract tests); shell permanent chrome is the decision-1 set (machine-checked nav + browser e2e). Subsystem chunks still compile; their burn is open #2274's; pattern picker/import-export/widget registry are open #2861/#2863/#2864's; worksurface tabs are open #2553's. Closing them in-lane would duplicate open issues' authority.
2. **AC2 + DoD — PROVEN.** 5/5 boundary fixture tests; gate first in build chain; fresh failing-build negative probe names the violating shell file; canvas ships as separate lazy chunks (DesignStudio 78.69 kB, DeckBuilder 31.48 kB).
3. **AC3 — PROVEN at the contract/browser seam.** 14 backend tests + fresh 3/3 real-App browser tests; authority chain `backend/main.py:100-157` → `/health` → `lib/packageMounts.ts` intact. Live multi-service deployment remains UNVERIFIED this round.
4. **AC4 — automated gate green fresh; exhaustive deployment-copy audit remains UNVERIFIED (unchanged from round 8).**
5. **AC5 — retirement consistency PROVEN fresh (89 entries / 78 tolerated importers); no route, store or authorization authority changed this round.**

## Verdict: BLOCKED (dependency-gated, handoff-ready)
Every in-lane criterion is re-proven green at this head; the single unmet fragment is gated on five open issues this lane must not duplicate. Rounds 6–8 emitted NEEDS-REPAIR without a nameable in-lane repair; repeating that verdict would be inaccurate. This round resolves the previous BLOCKED request by characterizing it precisely: not a develop-sync conflict (branch current with origin/develop 09ad85d61ee), but the dependency map above. The lane resumes the moment #2274 lands route burn and/or #2861/#2863/#2864 land the worksurface scope.

Progress: checked 1, done 0 (block external), skipped 0, errors 0.
