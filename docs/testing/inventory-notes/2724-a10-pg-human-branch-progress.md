---
inventory-delta:
  packages/maistro-core/tests: +1
---
# #2724 — independent progress beside an external-human pause on PostgreSQL

Adds one test to
`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`.
The existing sibling-retry case parks a system-owned external-result wait;
this case instead parks a human NodeRun and derives the typed external-human
interaction on an independently pooled peer. Before any response, the peer
must see the independent sibling completed in canonical PostgreSQL rows.
Settlement and recovery must complete the original Run once, preserving the
sibling NodeRun and Attempt without replaying completed work.

This is **library-seam evidence only**: authorization is fixture-supplied,
and no external HTTP, deployed invitation, OIDC or policy-bound signature is
exercised. It does not move `independent_branch_progress` into the HTTP pack's
covered vectors or authorize a certification claim. The required PG flag must
be set for certification validation; a skipped test is not evidence. No
production code, quality ledger or grant changes.

Validation: the PG suite runs 13 nodes with zero skips. An out-of-tree pytest
plugin that forces the production executor's `_edge_parallel` to return false
makes the new test fail at its completed-sibling assertion (zero sibling rows),
not at setup. The plugin is not installed in the normal run and makes no tree
edits. The unmodified production executor passes the test.
