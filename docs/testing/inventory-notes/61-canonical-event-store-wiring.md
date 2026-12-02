---
inventory-delta:
  packages/maistro-core/tests: +6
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
