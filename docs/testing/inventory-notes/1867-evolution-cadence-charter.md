---
inventory-delta:
  packages/hive-conductor/backend/tests: +8
---
# 1867-evolution-cadence-charter

`packages/hive-conductor/backend/tests/test_evolution_cadence_charter.py` is
new: 8 node IDs for the chartered Evolution cadence actor (#1867 owner
decision of 2026-12-01, recorded in ADR-113026-8c41). The file pins the full
decision table against the real paths: absent charter (no Run, honest
cadence status), foreign-scope charter, incomplete charter naming the missing
grant, deny-wins on a denied capability, valid charter (a canonical Run owned
by `svc-evolution-cadence` in the chartered workspace), revocation stopping
the cadence at the next tick, an admitted Run that later fails remaining a
Run failure with chartered provenance intact, and a manual human actor
staying usable with no background charter. The "valid" case is produced by
writing the real `canonical_project_memberships` charter row through the real
membership API — no actor-injecting autouse fixture, no admission bypass, no
invented principal, no task-service identity reuse.

One pre-existing test gained the charter row it now needs to reach the seam
it pins (`test_run_loop_captures_cycle_exception`), and the owner-degradation
test's exact probe count became a lower bound for the same reason; collected
totals move only through the 8 new IDs above.
