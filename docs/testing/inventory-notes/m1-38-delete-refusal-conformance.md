---
inventory-delta:
  packages/maistro-core/tests: +6
---
# m1-38-delete-refusal-conformance

CI repair for the Coverage gate's diff-coverage leg at head 56bbde21 (run
46548917768, job 142315685346): `sqlite_scope_store.py` measured 83.3% of 12
changed lines, uncovered 578 and 583 — the `Project has scoped resources` and
`Project has ProjectMembership records` refusals inside `delete`'s write
section, re-indented there by #38's orphan-window closure. Grep confirms no
test anywhere asserted either refusal; the conformance suite pinned only the
child-Projects and canonical-Runs shapes.

Two tests join `tests/projects/test_scope_store_conformance.py`, so each runs
against all three backends (2 tests x 3 `backend` params = +6 node IDs in the
`packages/maistro-core/tests` suite):

1. `test_delete_refuses_a_project_holding_scoped_resources` — a
   `put_resource` row refuses the delete (`ProjectNotEmpty`, "scoped
   resources"), and the refusal purges nothing: the Project and its resource
   both survive.
2. `test_delete_refuses_then_admits_a_project_once_its_memberships_gone` — a
   membership row refuses the delete ("Membership records"); after
   `remove_membership` the same delete succeeds, proving the refusal is about
   the rows, and the deleted Project then refuses `memberships_for` with
   `ProjectNotFound` rather than answering empty.

Binding evidence: the resources test was run against a mutated sqlite refusal
message ("MUTATED refusal") and failed on the sqlite leg; the exact coverage
the gate measures was reproduced locally —
`coverage run --branch --source=packages/maistro-core/src/maistro` over this
suite — and the JSON report shows 578 and 583 covered, previously absent.
Both tests pass on memory, sqlite and a real migrated PostgreSQL (pgvector,
alembic head) with `MAISTRO_REQUIRE_PG_LEGS=1`.
