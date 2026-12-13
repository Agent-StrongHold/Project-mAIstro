---
inventory-delta:
  packages/maistro-core/tests: +46
---
# 38 move authority under the lock, and the routing suite's durable legs

Two movements, both for #38 closeout:

- `packages/maistro-core/tests/projects/test_move_authority_race.py` (+4: two
  tests × the sqlite/postgres legs) pins the #1150 acting-principal write race
  on `move_project`: the administer grant is revoked between the pre-lock
  authorization and the write — the real resolver wrapped, not mocked, the
  revocation performed through the real `WorkspaceStore.remove_membership` —
  and the move must refuse with `ProjectScopeDenied`, leaving the tree where
  it was. A control beside it proves the same move succeeds with intact
  authority, so the refusal is not vacuous. Before the store fix both race
  legs failed (`DID NOT RAISE`); after it all four pass. The in-memory store
  is deliberately absent: it has no await between decision and write, so it
  cannot be the store that races — the same exemption
  `test_store_boundary_authority_race.py` records.

  A second pair in the same file (+4 more: two tests × the two durable legs)
  reaches the re-check's own refusals, which the first pair cannot: the
  pre-lock `_authorize_administer` refuses a blank principal and an unbound
  Workspace store before the lock, so the connection-bound re-check never
  sees them unless the state goes stale between the pre-lock answer and the
  lock. Both tests hand it that stale state through the same window — the
  re-check receives a blanked principal / the store is unbound after a
  successful pre-check — and pin that it refuses and the tree stays put. The
  diff-coverage gate had scored those two SQLite lines at 0% for exactly this
  reason (81.8% of 11 changed lines, uncovered 177 and 179).

- `packages/maistro-core/tests/tasks/test_workspace_routing.py` (+38: 19
  `spine`-fixture tests × the two added sqlite/postgres legs) now runs the
  routing criteria over every spine `wire_execution_spine` can wire instead
  of the in-memory store alone. The fixture's durable legs build the real
  `SqliteProjectScopeStore`/`PgProjectScopeStore` + `SqliteRunStore`/
  `PgRunStore` pairs and provision the fixed Workspace ids the bodies name
  through the canonical Workspace authority — production's own provisioning
  shape — because the durable `create_root` fences on canonical existence
  (#37) and a routed submission must find its Workspace there. The test
  bodies are unchanged; the memory leg is unchanged (no authority bound, so
  it keeps the pre-#37 create-any-root behaviour). The PostgreSQL leg admits
  under a fresh principal of its own — exactly the shared default-actor
  stamp is remapped — because the battery shares one migrated database and
  the per-principal active-Run ceiling counts across every Workspace, so a
  leg must neither spend the shared budget nor inherit what an earlier
  suite left on it (`test_pg_spine_crash_windows.py`'s filler-Run
  isolation; the production ceilings stay the defaults). The
  `_AuthorizedSpine` fence tests stay in-memory-only: they model fence
  semantics through a Workspace store the durable legs already exercise in
  `tests/persistence/test_workspace_scope_fence_pg.py`.

No existing test was removed, renamed, or weakened.
