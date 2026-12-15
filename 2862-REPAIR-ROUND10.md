# #2862 — Repair round 10: develop sync to 330ca84812 + full re-validation at merged head aa4f86c816

Date: 2026-12-15. Phase: repair (previous block: worker-requested BLOCKED).
Snapshot processed: this round handled exactly (a) the develop-sync block and
(b) fresh acceptance re-validation. No product code changed; no ledger rows
amended (the CI-repair vulture instruction is a no-op — the gate passes
exactly; see below).

## 1. The named previous block, resolved

- `git fetch origin develop` → develop tip moved `09ad85d61e` → `330ca84812`
  (#2898 "Stale-baseline gate", 15 files: quality.yml wiring, two new scripts,
  three quality json rows, 37+ tests).
- Overlap with this lane's diff vs merge-base: exactly one file,
  `ATTEMPT-RETRO.md`. `git merge origin/develop` → single content conflict
  there; resolved per house pattern (this lane's round-10 retro primary, the
  L2884 retro preserved as a historical appendix). Merge committed as
  `aa4f86c816`.
- Post-merge drift check: `git diff --numstat origin/develop HEAD -- quality/`
  shows only the three #2898 rows (branch-independence +10/-1,
  reachability-baseline 2/-1... precisely develop's delta) and
  `git diff 066984a984..HEAD -- quality/` lists exactly develop's three files
  — zero lane-ledger drift introduced by the merge.

## 2. Freshly executed battery at merged head aa4f86c816 (all exit 0)

| Gate | Result |
|------|--------|
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 8034 files already formatted |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI argv) | 1195 reviewed identities → 1195 findings, base 330ca84812cf / candidate aa4f86c81667 — no unbanked identities; no ledger amendment required |
| `uv run python scripts/check-stale-baselines.py --inventory quality/stale-baseline-inventory.json` (#2898, new) | `ok: 3 artifact(s) have unchanged derivation paths and matching bytes` |
| `uv run python scripts/capture-baseline-provenance.py --mode verify` (#2898, new) | `verified` (golden manifest, reachability baseline, model-egress) |
| `uv run python scripts/check-reachability.py` | 1628 production modules, 75 unreachable |
| `uv run pytest packages/hive-conductor/backend/tests/test_shell_package_contract.py packages/hive-conductor/backend/tests/test_degraded_mode_surface.py -q` | 14 passed |
| `uv run pytest tests/test_check_stale_baselines.py tests/test_capture_baseline_provenance.py packages/hive-conductor/backend/tests/test_design_loop_host_contract.py packages/hive-conductor/backend/tests/test_design_studio_time_travel_contract.py packages/hive-conductor/backend/tests/test_setup_first_run_questions.py -q` | 79 passed (develop-merged suites included) |
| `node --test tests/ci/shell-boundary.test.cjs` | 5/5 pass incl. static+dynamic negative fixtures |
| `npm run build` (frontend) | green: boundary check + tsc ×2 + vite |
| DoD negative probe (this head) | shell file re-exporting `./packages/canvas/DesignStudio` → boundary exit 1 `core.shell boundary violation (issue #2862)` → `npm run build` exit 1; probe removed same command, tree clean |
| `npx playwright test e2e/package-mount-report.spec.ts` | 3/3 passed (honest requires-package state; /decks same gate; mounted → contributed page) |
| `uv run python scripts/check-workspace-retirement.py` | 89 entries match tree; 78 tolerated importers → 78 |
| `uv run python scripts/check-frontend-no-bee-theme.py` | OK |
| `uv run python scripts/check-merge-markers.py` | ok |
| `uv run python scripts/check-shipped-surface-truth.py` | matrix complete |
| `uv run python scripts/check-suite-inventory.py` | 21 suites match recorded inventory |
| `uv run python scripts/check-frontend-typed-client.py` | 13 raw fetch + 46 hand-typed tolerated, none new |

## 3. Acceptance status at the merged head (evidence, not inheritance)

- **AC1 (core.shell owns only the seven worksurface surfaces; no page compiled
  in that fails "nearly every user needs this") — UNMET, dependency-gated.**
  `src/App.tsx:27-47` still lazy-imports ~21 subsystem pages (Approvals,
  Attention, AuditLog, Backlog, Capabilities, Chat, CLI, Containers, DagBuilder,
  DagRuns, Docs, Goals, Home, RSI, Memory, Missions, Quotas, Schedules,
  Settings, Profile, Credentials) and the fresh build emits the subsystem chunk
  set (Goals 10.38 kB, Backlog 22.75 kB, DagRuns 9.82 kB, DagBuilder 20.89 kB +
  ~15 more). All eight gate dependencies are OPEN at the dispatch snapshot
  (2026-12-15T01:52Z): #2274, #2551, #2861, #2552, #2553, #2554, #2863, #2864.
  The issue body declares "Depends on #2861, #2551, #2274". No in-lane repair
  exists that does not duplicate an open issue's authority (candidate repairs
  and rejection reasons recorded in `2862-REPAIR-ROUND9.md`; unchanged this
  round — the tree differs from round 9 only by develop's #2898 delta).
- **AC2 — MET.** App.tsx imports no package UI (verified by reading the import
  list and by the gate); DesignStudio/DeckBuilder/canvas UI live under
  `src/packages/canvas/` mounted through `src/packageRegistry.ts`;
  `scripts/check-shell-boundary.mjs` is the first step of `npm run build` and
  wired into lint; the fresh negative probe failed the build naming the
  violating file.
- **AC3 — MET.** `backend/main.py:115,157` records `app.state.optional_routers`
  served on `/health`; `src/lib/packageMounts.ts` projects it into the shell
  (`isContributionMounted` / `firstUnmountedRequirement`); `PackageMountGate`
  renders "requires package X" for unmounted packages; 3/3 e2e fresh.
- **AC4 — MET.** `check-frontend-no-bee-theme.py` OK (emoji matched in all
  escape forms); Workshop/Workshop Agent naming in the shell nav
  (`AppShell.tsx` fullNav = Home/Credentials/Settings per decision 1).
- **AC5 — MET.** `check-workspace-retirement.py` OK (89 entries, 78→78
  importers); vulture/reachability/stale-baseline/shipped-surface-truth/
  suite-inventory/typed-client all green at the merged head — no route, store
  or authorization authority duplicated by the split (the boundary gate +
  retirement ledger are the enforcement).
- **DoD — PROVEN.** "The split lands behind the existing CI gates with the
  boundary enforced by a failing build when violated": every executed gate is
  green at the merged head and the boundary violation demonstrably fails the
  build (probe above).

## 4. Verdict rationale

NEEDS-DEEP-REVIEW: all in-lane criteria (AC2–AC5, DoD) are freshly proven at
the develop-current merged head; AC1's end-state is externally gated by eight
open issues the issue body itself declares as dependencies. That is not a
mechanical repair (NEEDS-REPAIR would misdirect another worker round to invent
duplicate authority) and not MERGE-READY (AC1 unproven). The decision is an
owner/supervisor one: either land #2861/#2551/#2274 (then #2863/#2864,
#2552/#2553/#2554) and let this lane close AC1 by route burn per
ADR-120326-b51e decision 7, or re-scope #2862 to separate the landed
host/shell-boundary slice from the worksurface/burn scope.
