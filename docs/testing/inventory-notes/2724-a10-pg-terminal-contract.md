---
inventory-delta:
  packages/maistro-core/tests: +3
---
# #2724 — external-human contract refuses terminal work on real PostgreSQL

Adds three parameterized nodes to
`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`.
The tests compose A1's typed external-human interaction request with A8's
canonical PostgreSQL Run/continuation stores. A request is derived while its
NodeRun is waiting, then retained across cancellation or timeout. A fresh
independent-pool replica must refuse the stale response without rewriting
answers, settlement evidence, attempts, NodeRuns or Run state, and must not
resume terminal work. The answered case is a positive control: the same
request/answer shape queues and completes live work exactly once.

This closes a **library-seam evidence gap**, not the production certification
blocker. Operator authorization is supplied by the existing fixture; these
nodes do not prove external identity, assurance enforcement, invitation
persistence, shipped HTTP-to-graph composition, deployed email or live providers.
`MAISTRO_TEST_PG_DSN` must point to a migrated database; skipped nodes are not
positive certification evidence. No production code, quality ledger, grant or
evidence claim is changed.

Validation and acceptance disposition are recorded in
[the current attempt](../issue-2724-current-attempt.md).
