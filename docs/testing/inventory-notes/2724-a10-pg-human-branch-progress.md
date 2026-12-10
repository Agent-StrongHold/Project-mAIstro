---
inventory-delta:
  packages/maistro-core/tests: +2
---
# #2724 — independent progress beside an external-human pause on PostgreSQL

Adds two parameterized nodes in
`packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py`,
reusing the fixture and shared probe in `test_pg_external_settlement_replicas.py`.
Expected failures live separately because the existing certification regression
requires every test definition in the original PG suite to remain citable.
That gate initially rejected the mixed placement; no gate or assertion was
weakened to resolve it. The positive-suite test definitions remain unchanged.
The existing sibling-retry case parks a system-owned external-result wait;
these cases instead park a human NodeRun and derive the typed external-human
interaction on an independently pooled peer. The single-hop control proves a
completed sibling is visible in canonical PostgreSQL rows and survives
settlement/recovery without replaying its NodeRun or Attempt.

The three-hop requirement reproduces the progress gap described by the frozen
#2721 delivery audit: independent successors are deferred until the external
human answers. It is a strict expected failure of a dedicated exception type,
raised only after post-settlement recovery proves that the whole branch is
valid, completes once, and preserves the first sibling's identity/evidence.
An unrelated failure cannot satisfy the xfail. This failing requirement is not
certification coverage; correcting A8 must eventually turn it into XPASS.

This is **library-seam evidence only**: authorization is fixture-supplied,
and no external HTTP, deployed invitation, OIDC or policy-bound signature is
exercised. It does not move `independent_branch_progress` into the HTTP pack's
covered vectors or authorize a certification claim. The required PG flag must
be set for certification validation; a skipped test is not evidence. No
production code, quality ledger or grant changes.

Sensitivity control: an out-of-tree pytest plugin that forces the production
executor's `_edge_parallel` to return false makes the single-hop node fail at
its completed-sibling assertion (zero sibling rows), not at setup. The plugin
is not installed in the normal run and makes no tree edits. Run with
`--runxfail` to expose the separate multi-hop requirement failure.
