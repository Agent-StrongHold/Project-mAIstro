---
inventory-delta:
  packages/maistro-server/tests: +2
---
# 2724 shipped gateway composition carries the canonical continuation

`packages/maistro-server/tests/api/test_interaction_invite_store_composition.py`
gains 2 nodes (+2 in `packages/maistro-server/tests`); the 3 existing
composition tests now pass the durable store argument to
`_compose_interaction_gateway(spine_pool, graph_run_store)` — same assertions,
updated call signature.

`maistro_server.main._compose_interaction_gateway` binds
`ExternalCanonicalSettlement` to the Container's `graph_run_store` in both
branches (durable PostgreSQL invite store and process-local reference). This
is where the parallel-record defect was invisible: settlements succeeded and
nothing resumed. The composition is now asserted, so a missing continuation
fails a test instead of failing silently in production:

- `test_both_compositions_carry_the_canonical_settlement_continuation`
- `test_no_durable_store_composes_without_a_continuation`
