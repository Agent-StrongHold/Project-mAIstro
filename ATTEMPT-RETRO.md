# ATTEMPT-RETRO — #2862 verify/writer round 3 (L2862), head 2aeb2c3429

## What I tried
- Read issue #2862 (body + 40 comments), dispatch context, prior result.json
  (job b972db5f, verdict NEEDS-REPAIR at this same head), 2862-VALIDATION.md,
  inventory note, ADR-120326-b51e (decisions 1 and 7), sibling issues
  #2860/#2861/#2863/#2864.
- My job directory had NO driver check-*.log files, so I re-executed the whole
  battery myself (no tree edits): ruff check/format, mypy 10-package argv,
  `node --test tests/ci/shell-boundary.test.cjs`, hive backend contract suites
  (shell package contract + degraded mode 14 passed; design-loop/time-travel/
  setup 23 passed), a11y/harness-closure tests 15 passed, retirement/bee-theme/
  design-egress/secret-labels/merge-markers gates, full suite inventory
  (21/21 match, 41530 ids), fresh `npm run build` + `npm run lint`,
  Playwright `e2e/package-mount-report.spec.ts` 3/3.
- Independently proved the DoD failing-build mechanism with an out-of-tree
  fixture: shell file importing `../packages/canvas/...` → gate exit 1 naming
  the file; same tree clean → exit 0.
- Appended verification round 3 to
  docs/testing/inventory-notes/2862-core-shell-boundary.md (no test delta).

## What worked
- Every AC except AC1 re-proven at this head with executed commands:
  AC2 (registry-only imports, separate DesignStudio/DeckBuilder chunks, build
  + lint boundary gates), AC3 (backend/main.py:108-157 optional_routers
  authority → lib/packageMounts.ts projection → PackageMountGate; 14 backend
  + 3 e2e), AC4/AC5 at gate depth (89 retirement rows, canvas KEEP rows at
  package paths; bee-theme escape-aware gate), DoD (ci.yml:1802 node --test
  wiring + independent negative probe exit 1).

## What didn't
- AC1 remains unmet, unchanged in kind: App.tsx:29-53 lazy-imports ~22
  subsystem pages and the fresh build ships their chunks (Goals 10.38 kB,
  Backlog 22.75 kB, DagRuns, DagBuilder, Capabilities, Missions, Quotas,
  AuditLog, Containers, Schedules, …); AppShell.tsx:41-110 keeps them as
  permanent primary-nav entries, contradicting ADR decision 1. Pattern
  picker/import/export/widget-registry surfaces absent; #2861 owns those
  protocols and does NOT depend on #2862, so this shell-scope criterion
  stays #2862's own acceptance. My role (verify/writer, "do not edit the
  tree") forbids implementing that migration here.
- Hosted CI for 2aeb2c3429 remains UNVERIFIED from this lane.

## What might work next
- Repair round (implementation lane): migrate subsystem surfaces to
  contextual Project hosts (existing ProjectHost page + #2553/#2554
  composition), prove each replacement, THEN remove its route/nav row per
  ADR decision 7 — never a route purge. Rework AppShell fullNav to
  manifest/contextual entries; land pattern picker/import/export/widget
  registry as shell-owning surfaces only after #2861's protocols exist.
- Then re-run this battery plus an integrated docker-compose UI run, and
  wait for hosted CI conclusions before any merge claim.
