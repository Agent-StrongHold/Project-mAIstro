---
inventory-delta:
  formal/: +65
  packages/hive-conductor/backend/tests: +49
  packages/maistro-bootstrap/tests: -173
  packages/maistro-canvas/tests: +14
  packages/maistro-core/tests: +890
  packages/maistro-design/tests: +5
  packages/maistro-evolve/tests: +59
  packages/maistro-ext-harness/tests: +9
  packages/maistro-ext-sdk/tests: +4
  packages/maistro-registry/tests: +22
  packages/maistro-rsi/tests: +41
  packages/maistro-server/tests: +16
  packages/maistro-turing/backend/tests: +17
  packages/maistro-turing/tests: +4
  tests/: +6
---
# fleet-factory-builders-integration

Net collected node-ID deltas for the Fleet & Factory / Builders harness / Workshop
library integration branch:

- `packages/maistro-bootstrap/tests` (-173) and `packages/maistro-core/tests` (+890):
  consolidated legacy Builders runtime tests from `maistro-bootstrap` into
  `maistro-core` per ADR-121526-610a (keeping `maistro-bootstrap` installer-only),
  plus new Builders verification, retrospective, delegation grant, worktree resume,
  dispatch context, local CI, CI triage, shadow pricing, quota pacing, shadow/activation,
  named-ops, model pack, compound-bash, hunk-apply, Workshop library interchange,
  and 100% killable-mutant coverage contract tests.
- `formal/` (+65): added I33–I44 stateful, concurrency, security fuzz, session
  consolidation, outbox/bus, router, A2A delegation, server auth/rate-limit,
  DAG validator, and cross-package contract property suites.
- `packages/hive-conductor/backend/tests` (+49): added Workshop SSE stream,
  lock-free evidence export, Phase 2 Event Bus/auto-actions/governance integration,
  and hunk-apply / alignment seam tests.
- Sibling packages (`maistro-canvas` +14, `maistro-design` +5, `maistro-evolve` +59,
  `maistro-ext-harness` +9, `maistro-ext-sdk` +4, `maistro-registry` +22,
  `maistro-rsi` +41, `maistro-server` +16, `maistro-turing` +4,
  `maistro-turing/backend` +17, `tests/` +6): added 100% killable-mutant coverage
  contract suites and mutation-target regression tests.
