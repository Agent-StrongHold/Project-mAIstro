---
inventory-delta:
  packages/maistro-core/tests: +103
---
# 3104-prerequisite-dedupe

One hundred and three node IDs across two new files in
`packages/maistro-core/tests/backlog/`, implementing #3104's deduplicated
shared prerequisites on the generic #82/#100 backlog.

- `test_prerequisites.py` (28 node IDs) — the pure contract: scope identity
  dedupes on work, not workers (same contract → one key/item id; a different
  input revision, verifier contract, Goal, workspace, or explicit replication
  → separate); combined seam verification (agreeing complementary lanes pass
  and share their evidence union; a disagreement at a seam field fails with a
  conflict naming the field, lanes, and values; the unchanged evidence is
  preserved and the repair routing references it; a lane that is not
  individually green is a lane failure, not a seam conflict); and the lane
  coordination policy (admit/join/compete/split/stop directives, one claim
  for same-key requesters, replication families compete, complementary
  contracts split under a shared seam id, joins spend no capacity,
  deterministic output).
- `test_prereq_gate_conformance.py` (75 node IDs, parametrized over the
  memory reference, the SQLite twin, and the PostgreSQL twin) — the durable
  contract: one wake delivers the same evidence to every waiter; stale actors
  are fenced out of consuming someone else's wake; a landing under a
  superseded Goal revision fences every wait instead of waking it; the first
  landing is authoritative (re-wake refused); a pending (woken, unconsumed)
  wait is returned on redeclare rather than forked, while a consumed one
  starts fresh; the coordinator on real stores produces one item, one claim,
  and one wait per requester under `asyncio.gather` (no overspend), separate
  lanes for different contracts, Goal linkage carried exactly; landing
  requires holding the claim and evidence; death before admission (lapsed
  lease reclaimed by the next requester), after claim, and before wake
  delivery loses no coordination state across store reopen (durable twins
  only — the reference has no substrate to reopen). The PostgreSQL leg was
  executed for real against a migrated `pgvector/pgvector:pg18` server at
  Alembic head `081` (`MAISTRO_REQUIRE_PG_LEGS=1`: 25 passed, 0 skipped).

Nothing moved between suites and nothing was removed.
