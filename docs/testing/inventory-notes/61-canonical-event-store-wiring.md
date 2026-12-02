---
inventory-delta:
  packages/maistro-core/tests: +7
---

Issue #61 canonical Event convergence tests. The first slice added one test
proving required canonical EventBus persistence fails closed before fan-out;
existing composition tests verify the Container's backend-selected EventStore
reaches governed effect context and compatibility traffic. The recovery-wiring
slice adds five more: the Container's canonical recovery sink shares the one
backend store with governed effects, the ordinary sweep persists one
Workspace-scoped envelope before legacy delivery, a replayed recovery fact
keeps one sequence and one legacy delivery, a failed canonical append raises
with nothing published, and the negative regression proves deliberately
bypassing the canonical publisher (the pre-#2468 bus bridge) mints a second
canonical fact with a second sequence. The Conductor recovery-tick tests were
updated in place (no additions) to assert the canonical sink, not the
compatibility bus, is the recovery events authority.

2026-12-02 validation round: adds the PostgreSQL oracle this issue's first
acceptance bullet names — the Container recovery sweep persists exactly one
Workspace-scoped envelope with full identity into the backend-selected
PgEventStore, a restarted pool/store instance reads back the same event id and
sequence, and a sweep replay allocates no second Workspace sequence. Skips
without MAISTRO_TEST_DATABASE_URL, like the sibling PG evidence suites.
