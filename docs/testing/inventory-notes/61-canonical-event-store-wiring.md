---
inventory-delta:
  packages/maistro-core/tests: +6
---

Issue #61 canonical Event convergence tests: the Container's recovery-sink
wiring suite. Six tests prove the ordinary recovery sweep persists one
Workspace-scoped envelope with full Run identity before legacy delivery, a
replayed recovery fact keeps one sequence and one legacy delivery, a failed
canonical append raises with nothing published, deliberately bypassing the
canonical publisher (the pre-#2468 bus bridge) produces no canonical fact and
one ADR-086 log row per delivery, and the PostgreSQL oracle carries the
identity across a store restart. Skips without MAISTRO_TEST_DATABASE_URL,
like the sibling PG evidence suites.

2026-12-02 develop-sync round: the branch was merged with origin/develop,
which had landed the evolved #61/#2468 production wiring (the publisher over
`_wire_capability_effects`' backend store, `_recovery_events()` with live
Run-store rebinding, and the #2506 projection registry). The merge resolution
adopts develop's production shape; this suite is the surviving lane delta and
was adapted to those APIs. A seventh lane test (required canonical sink
failure aborts bus fan-out) was superseded by develop's own
`test_authoritative_subscriber_failure_is_not_swallowed`, so the recorded
delta drops from +7 to +6.
