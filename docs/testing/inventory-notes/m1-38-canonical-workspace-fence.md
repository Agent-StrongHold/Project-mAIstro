---
inventory-delta:
  packages/maistro-core/tests: +12
---
# m1-38-canonical-workspace-fence

The 2026-11-21 M1 root-integrity audit's repair, implemented at this head. The
audit's source path was live: `WorkspaceRoutingAdmitter.admitter_for` returned
cached bindings or minted a Root from the caller-supplied id, and
`create_root_in` checked only blankness before the insert — so an unknown or
deleted Workspace id could mint Project/Run authority the canonical Workspace
store does not own, and a Workspace deleted under a cached binding kept
serving admissions.

Repair (production code, `maistro-core`):

- **Route fence, cache hit and miss**: `WorkspaceRoutingAdmitter` takes an
  optional Workspace authority (`workspaces=` or `set_workspace_authority`);
  `admitter_for` re-checks canonical existence *before* the cache lookup, so a
  binding cannot outlive its Workspace and an unknown id writes zero Root/Run
  rows (`WorkspaceNotFound`).
- **Store fence**: all three scope stores gain `set_workspace_existence`. The
  three Workspace stores register it at pairing time. On PostgreSQL the fence
  is `SELECT ... FOR SHARE` on the canonical_workspaces row *inside the
  caller's transaction* — the lock `PgWorkspaceStore.delete`'s new leading
  `FOR UPDATE` conflicts with, which orders delete-vs-admit on the Workspace
  row itself (no deadlock: both sides touch the Workspace row first, then
  Projects) and makes "root minted" and "workspace deleted" commute only as
  refuse-or-purge. On SQLite the fence reads inside the shared
  `BEGIN IMMEDIATE` section the delete also writes under; on the in-memory
  leg the fence check and insert are one straight-line non-suspending
  section, so no interleaving can occur (the suite's standing doctrine for
  that leg).
- **Compatible bootstrap ordering**: the Container provisions the
  deployment-default Workspace row through `WorkspaceStore.create` (the
  #1121 transactional path, adopting the Root the spine's prime already
  minted) and only then attaches the authority — existence is enforced once
  the identity every route resolves actually exists.
- **Unpaired stores unchanged**: a bare scope-store fixture (no Workspace
  store paired) keeps its legacy behaviour; the fence is a property of the
  production pairing, which is why registration happens in the Workspace
  stores' constructors. This is the "mechanically equivalent invariant" in
  place of the Project→Workspace FK migration 019 deferred, whose legacy
  orphan rows keep their explicit non-destructive disposition (documented in
  019; read-only, no backfill, historical Run Workspace/Project IDs
  untouched — #37 owns one-owner convergence).

Tests: `TestTheCanonicalWorkspaceFence` (all three backends; the PG leg on a
real migrated server) — unknown-id refusal with a raw-SQL zero-row count,
deleted-then-reused refusal on a fresh store, paired-workspace root
uniqueness, and the deterministic delete/admit race (admission parked behind
the held row lock, asserted structurally before release, then refused).
Routing tests pin the route-level refusals (unknown id, task route, cached
binding, deleted default). Eleven container-level fixtures that minted Roots
for synthetic ids now provision through `container.workspace_store` — the
refusal they previously exercised silently is the behaviour the audit
required. Regression direction verified: `git apply -R` of the source patch
makes 5 fence tests fail; re-applied, all pass.

Evidence at this head: full core suite 10530 passed (memory/SQLite legs);
workspaces+projects+routing conformance with `MAISTRO_REQUIRE_PG_LEGS=1`
against pgvector:pg18 migrated through `alembic upgrade head`: 174 passed /
5 documented skips, including all three fence tests on the postgres leg.
mypy strict clean on the changed packages; ruff check/format clean.

## Develop-sync resolution (this round)

The branch's own fence above was superseded by develop's evolved #37
implementation (arrived with the 1221-commit sync of `origin/develop`
`f4579ae0`): the canonical existence check now lives inside `create_root`
itself on every leg — `bind_workspace_store` pairing (memory),
`SELECT ... FOR UPDATE` on the Workspace row inside `create_root_in` plus the
`canonical_projects → canonical_workspaces` RESTRICT foreign key (migration
073, PostgreSQL), and a provisioned-database check under the caller's `BEGIN
IMMEDIATE` (SQLite); the router re-resolves the Root through `create_root` on
every admission and drops a stale cached binding; the Container provisions the
configured Workspace at composition (`_provision_configured_workspace`) and
proves the fence eagerly via `admitter_for`. This round's resolution takes
develop's implementation wholesale and re-applies only what develop lacked:
the SQLite delete/create-run orphan-window closure (see
`m1-38-run-delete-race-closure`), re-based onto develop's shared
`connection_transaction_lock`. The routing-side fence tests here were replaced
by develop's equivalents (in the baseline); this note's delta shrinks to the
conformance suite's `TestTheCanonicalWorkspaceFence` (+4), whose PostgreSQL
race leg was adapted to the new RESTRICT foreign key: the raw row-DELETE form
the leg used to force is now refused outright by the schema, so the leg races
the store's own purge-then-row delete and asserts the same park-then-refuse
against the committed absence.

Evidence at the sync-resolution head: full core suite 17528 passed
(memory/SQLite legs); workspaces+projects+runs+tasks conformance with
`MAISTRO_REQUIRE_PG_LEGS=1` against a freshly migrated pgvector:pg18 database
(`alembic upgrade head` to migration 075): all
`TestTheCanonicalWorkspaceFence` postgres legs green including the adapted
delete/admit race; regression direction re-proven (`git apply -R` of the
orphan-window source patch makes all three race tests fail; re-applied, all
pass); mypy clean with the canonical seven-package command; ruff
check/format clean tree-wide.
