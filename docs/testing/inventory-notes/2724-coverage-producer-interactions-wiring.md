---
inventory-delta:
  tests/: +0
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2724 CI-repair: coverage-postgres producer wiring, no suite inventory movement

Repair round at base `c6dc126575cf205c4504ee0aee6e9ac4953d33f0` (lane
auto-2724-2724-certify-external-interaction-production). The required hosted check
`Coverage gate (publish-set floor + diff coverage)` failed on
`packages/maistro-core/src/maistro/interactions/pg_store.py` (31.7% of 63 changed
lines) because the suite that covers it —
`packages/maistro-core/tests/interactions` — was named in no workflow, so the
`coverage-postgres` producer never executed its PostgreSQL-gated durable legs.
The suite now joins that producer's schema step and stamp manifest, and
`tests/fixtures/ci_quality_obligations.json`'s `coverage_jobs['coverage-postgres']`
digest was re-pinned to the recomputed value (`cdfdf85b38e4…`) — the contract test
`tests/test_ci_quality_split.py::_assert_contract` pins that digest and passes.

No test node was added, removed, renamed, or re-parametrized anywhere:

- `tests/test_external_interaction_production_vectors_2724.py` received
  docstring/comment and `BLOCKED_VECTORS` reason-text corrections only (claim
  drift: the texts still said startup wires the process-local reference store,
  false since `2b58edd67e`). Same 34 collected nodes (31 passing, 3 strict
  xfail) before and after.
- `tests/`, `packages/maistro-core/tests`, `packages/maistro-server/tests` node
  counts unchanged; `check-suite-inventory.py` passes for both suites.

Ledger truth fixes accompanying the same round (no collected-node effect):
`quality/durable-table-retention.json` (false `settlements_for_invite` read-path
claim corrected; raw-credential-at-rest divergence recorded),
`docs/testing/issue-2724-certification-evidence.json` (same divergence recorded
in the DOD note), `docs/testing/issue-2724-current-attempt.md` (round entry +
closure-keyword precondition enumerated for all four affected commits).
