# Epic #12 — canonical ownership and reusable definitions

## Frozen scope and status

This is a **decomposition, not implementation or epic closure**. The companion
[JSON seed list](epic-12-slices.json) has the same seven slices in dependency
order. Slugs identify work packages, not new authorities or replacements for
existing issues. Seeded work must retain the immediate owners below.

Evidence snapshot: supplied `dispatch-context.json`, captured 2026-12-11,
issue #12 and direct-child bodies #37, #38, #39, #40 and #556, with nested
#158/#234, #297, #516, #1121 and #1419 context. The captured `sub_issues`
endpoint is empty; the explicit hierarchy in the epic body is authoritative
for this plan. No GitHub re-enumeration was performed. Code/test inspection is
at `47fe63e702418cf271e00f80511f27ace619173c`, not the older SHAs cited by issues.
Closed issue state and AC markers are not acceptance evidence.

### Governing decisions and reconciliation

- Accepted [ADR-081226-9944](../adr/ADR-081226-9944-canonical-product-hierarchy-and-ownership.md):
  Workspace/Membership owns identity; Project files mutable objects; templates
  remain Workspace-wide. Preserve `Goal -> Graph -> Run -> NodeRun -> Attempt`;
  no competing Goal store, scheduler, lifecycle, event or authorization owner.
- Accepted [ADR-081426-b1d3](../adr/ADR-081426-b1d3-project-scope-tree.md):
  exactly one immutable Root; same-Workspace acyclic tree; nearest creation
  defaults; resources flow downward; accumulated denies win.
- Accepted [ADR-081226-e626](../adr/ADR-081226-e626-persona-surface-model.md):
  Persona is taste/purpose/defaults, never authorization. Its amendment defers
  Persona-driven UI surface selection; do not revive the removed mode toggle.
- Accepted [ADR-081226-bb3a](../adr/ADR-081226-bb3a-template-object-provenance-semantics.md)
  and [SPEC-081226-bb3a](../specs/SPEC-081226-bb3a-template-object-provenance-semantics.md):
  immutable exact versions, copy plus provenance, runtime-state exclusion,
  legacy projections and explicit audited candidate promotion.
- Accepted [ADR-092326-97c4](../adr/ADR-092326-97c4-shared-postgres-workspace-owner.md):
  shipped Hive/server share canonical PostgreSQL; Hive does not migrate or use
  recovery evidence as durable authorization. Preserve the explicit ephemeral
  development exception rather than treating it as the shipped authority.
- [ADR-120226-b0d9](../adr/ADR-120226-b0d9-execution-record-shape-closes-r12.md)
  and [ADR-082926-65bf](../adr/ADR-082926-65bf-template-versions-hold-a-candidate-before-they-become-active.md)
  are **Proposed**. Their existing implementations are salvage, not permission
  to narrow Accepted R12/R14. Slice 6 needs owner disposition of fragment
  ambiguity and historical invalid rows; this plan does not ratify a design.

### Current-source anchors: preserve, do not rebuild

Paths below are relative to the repository root.

| Evidence | What it establishes / does not establish |
| --- | --- |
| `packages/maistro-core/src/maistro/tasks/admission.py:565-623` | `admitter_for` re-resolves Root on cache hits and misses already; old issue prose saying it never checks is stale. This alone does not serialize authorization with Run commit. |
| `packages/maistro-core/src/maistro/projects/pg_scope_store.py:201-262` | Root resolution locks canonical Workspace existence. Not an end-to-end authorized admission proof. |
| `alembic/versions/073_workspace_tombstones_and_project_fk.py` | Tombstones, a NOT VALID Project→Workspace FK, quarantine and protected-history disposition already exist. Verify migration behavior rather than add another FK migration. |
| `packages/hive-conductor/backend/services/workspace_authority.py:310-431` | Durable interrupted imports quarantine; fresh identity/roster creation is atomic; tombstoned IDs cannot reimport. Do not restore automatic durable roster replay. |
| `packages/maistro-turing/backend/execution.py:86-200` | Reachable composition still constructs private in-memory Workspace/Project/Run stores; deterministic IDs do not make their membership authority shared. |
| `packages/maistro-core/src/maistro/graph/definitions.py:22-249` | Name checks plus canonical-status/sibling-evidence structural detection already exist. `RUNTIME_STATE_UNENFORCEABLE` is not evidence that all structural enforcement is absent. |
| `packages/maistro-core/tests/graph/test_template_runtime_record_shape.py:465-668` | Existing persist-time mutation, canonical-byte reconstruction and detector-disable tests must be retained; PG variants need a real server. |
| `docs/architecture/CONVERGENCE-MATRIX.md:133` | Workspace row still describes missing FK/cache fences now present in code; update only after behavioral evidence, not as proof by itself. |

## Dependency order

```text
1 workspace-import-authority
  -> 2 root-project-integrity
       -> 3 workspace-admission-fences [consumes #1150]
       -> 4 turing-shared-workspace-owner [coordinates #54/#753, #859/#2209]
1 -> 5 persona-legacy-definition-convergence
2 + 5 -> 6 template-runtime-boundaries
1 + 2 + 3 + 4 + 5 + 6 -> 7 canonical-ownership-acceptance
```

Slices 3/4/5 may proceed in parallel once their listed prerequisites hold;
numbering is a topological order, not a priority override. External issue
references are dependencies from the frozen evidence, **not** work dispatched
by this plan. Do not duplicate their implementation lanes.

## 1. Complete canonical Workspace recovery and representation ownership

**Slug:** `workspace-import-authority` · **P0** · **Owner:** #37 with #1419.
**Depends on:** none; build on #516/#1121/#1149 and current import quarantine.

**Scope:** finish the fact-by-fact map for canonical Workspace/Membership,
Hive presentation, import journal/quarantine and ephemeral recovery mirror.
Audit their read/write consumers and retention/recovery purpose. Repair only
proven stale-authority paths in `services/workspace_authority.py` and canonical
`maistro/workspaces` stores. Keep presentation gaps distinct from authorization.

**Acceptance:**
- All ordinary durable creates, edits, membership changes, revocations and
  deletes use the canonical owner. Retained copies are projections or bounded
  recovery evidence with no independent authorization writer.
- Missing, corrupt and interrupted journals cannot resurrect deletion or replay
  revoked membership, including concurrent first-import/revoke and delete.
  Quarantine preserves auditable source/reason and never silently marks success.
- Hive/server reads agree on ID and membership after separate-client mutations
  and process restart on shared PG; SQLite has equivalent durable semantics.
  Timestamp migration is host-timezone independent; last-owner protection holds.
- Publish the verified representation/retention explanation required by #1419;
  record cleanup ownership without inventing retention durations. A transparency
  page alone is not completion.

**Tests/evidence seam:** extend only uncovered cases in Hive
`test_workspace_authority.py`, `test_workspace_authority_durable.py`, and core
`workspaces/test_workspace_import_identity_durable.py`,
`test_workspace_tombstones.py`, `test_workspace_store_conformance.py`.

## 2. Prove Root Project lifecycle and orphan disposition

**Slug:** `root-project-integrity` · **P1** · **Owner:** #38 with #37.
**Depends on:** slice 1's canonical owner; preserve #1121/#1147/#1148.

**Scope:** verify current transaction/constraint fences across memory, SQLite
and PG, bootstrap binding/order and migration 073. Review the existing
non-destructive orphan disposition before any change. Do not lazily regenerate
Root identity to hide a partial lifecycle failure.

**Acceptance:**
- Canonical Workspace create/delete and Root/member changes are failure-atomic;
  injected failures/crashes reopen as both records or neither, never a usable
  Workspace without its immutable Root. Concurrent first admissions return one
  persisted Root across independent connections.
- Unknown/deleted IDs cannot create Roots through direct or routed supported
  APIs. Unbound-memory/no-Workspace-table bootstrap exceptions are unreachable
  from initialized production composition; database faults fail closed.
- Migration preserves quarantine payload/provenance and immutable historical
  Run/Project scope. Protected-history orphans remain readable but cannot admit
  new work; exercise upgrade/retry on a disposable pre-fence database. NOT VALID
  is not a claim that every historical row already satisfies the FK.
- Preserve cross-Workspace/cycle refusal, SQLite concurrent move serialization,
  deterministic membership/revocation and illegal Root move/delete refusal.

**Tests/evidence seam:** core `projects/test_create_root_workspace_fence.py`,
`persistence/test_workspace_scope_fence_pg.py`,
`persistence/test_workspace_orphan_disposition_migration.py`, Project and
Workspace conformance suites. The migration test downgrades a database: run
only against dedicated scratch PG, never shared application data.

## 3. Fence scoped admission across caches and concurrent revocation

**Slug:** `workspace-admission-fences` · **P0** · **Owner:** #37/#38;
retain #158 → #234 ownership for the HTTP scope handoff.
**Depends on:** slice 2; consume #1150's acting-authority serialization and
coordinate the existing atomic task-admission owner (`admitter_for`,
`tasks/admission.py:565-623`), not a second coordinator.

**Scope:** exercise real task submission through Hive's production
`MaistroServerTaskBackend` and server composition, including warm bindings and
shared-database races. Root-existence checks and idempotency-row fencing are
not substitutes for membership authorization at the commit boundary.

**Acceptance:**
- A supported task route and `admitter_for`/`admission_scope` refuse unknown or
  deleted Workspace IDs, warm cache included, before any resulting Root/Run
  writes. Two legal Workspaces yield distinct correct Project scope read back
  from durable Runs and captured Graphs; unscoped tasks use the explicit default.
- Non-member submissions preserve the existing 403 contract. Separate PG
  connections deterministically order revoke/delete/move against admission and
  prove no unauthorized/orphan Root or Run commits; test both race orderings.
- Existing Run history remains scoped and inspectable; changing/deleting the
  default Workspace cannot strand unrelated Run transitions or lookups.
- Preserve downstream resources, deny-overrides, explicit delegation, legal-move
  validation and historical scope immutability. Consume #1150's race proof,
  rather than treating #1148 target-membership uniqueness as equivalent.

**Tests/evidence seam:** core `tasks/test_workspace_routing.py`, PG Run/task
admission tests and actual Hive/server route tests. At least one test must
traverse the production HTTP backend, not just a mocked admitter or local queue.
A controlled bypass of the existence/authority fence must fail the negative suite.

## 4. Converge reachable Turing onto the shared Workspace owner

**Slug:** `turing-shared-workspace-owner` · **P0** · **Owner:** #37 with
reachable-path owners #54/#753; coordinate #859/#2209, do not assume delivered.
**Depends on:** slices 1 and 2.

**Scope:** replace production private-authority composition in
`packages/maistro-turing/backend/execution.py` through existing canonical
composition/store contracts. Make any intentionally process-local development
profile explicit. No cognition activation, new scheduler or Turing Goal store.

**Acceptance:**
- Reachable authenticated Turing requests resolve the same authorized Workspace,
  membership and Root as Hive/server; deterministic per-user IDs alone do not
  pass. Reuse existing Run/NodeRun/Attempt admission and retention semantics.
- Cross-client revoke/delete is effective on the next Turing operation and on
  a warm scope cache; restarting/adding a replica cannot reprovision deleted
  identity or recover authority from private memory.
- Shared durable backend unavailable means refusal before execution, not silent
  fallback. New-process PG restart retains scope/Run correlation; test the
  explicit ephemeral profile separately without claiming durable convergence.
- Existing security, retention and deferred-cognition boundaries remain intact.

**Tests/evidence seam:** package-scoped Turing backend execution/security tests,
plus a shared-database cross-client test consuming slice 3's canonical fences.

## 5. Verify Persona ownership and legacy definition projections

**Slug:** `persona-legacy-definition-convergence` · **P1** · **Owner:** #39
with #297; catalog behavior remains #556's acceptance dependency.
**Depends on:** slice 1; preserve shipped Persona/import/registry work.

**Scope:** trace `maistro/personas`, agent materialization/factory and legacy
agent/recipe/DAG projections into canonical Persona/NodeTemplate/GraphTemplate.
Classify remaining reusable families rather than mapping every domain asset to
an executable template or deleting legitimate formats indiscriminately.

**Acceptance:**
- One live Persona owner per Workspace with durable cardinality enforcement;
  purpose, taste and style are independent. No permission, credential visibility
  or execution identity can be gained through Persona preferences or edits.
- Creation defaults resolve Workspace → Persona → Project ancestors → target,
  nearest wins, then belong to the object; later edits/moves do not reapply them.
- Reusable agent and graph/workflow imports preserve original format/source/
  version where available. Execution-time AgentSpec/Task data is rejected or
  split through `separate_runtime_state`, never relabeled as a definition.
- Former duplicate definition stores are retired or import/export projections;
  actual built-in registry persistence is exercised without nonexistent imports
  or a swallowed packaging failure (#297). Do not rebuild already landed fixes.
- Catalog add/remove changes neither template hashes nor existing instances.
  Preserve the accepted deferral of Persona-driven UI surface selection.

**Tests/evidence seam:** Persona store/conformance/default-resolution tests,
`graph/test_legacy_import_provenance.py`, `graph/test_template_adapter.py`,
agent factory/registry tests and `scripts/check-cross-package-imports.py`.

## 6. Complete structural runtime exclusion at template boundaries

**Slug:** `template-runtime-boundaries` · **P0** · **Owner:** #40/#556.
**Depends on:** slices 2 and 5 for integrated scope/projection proof; semantic
review and core regression work can start independently.

**Scope:** preserve existing detector and all six Node/Graph template stores.
Resolve Accepted R12 versus Proposed b0d9's fragment/compatibility limitations.
Audit create/update/save/persist/reconstruct/instantiate and execution→template
adapters, including in-place mutation and embedded Nodes. No bare-word blacklist.

**Concrete local evidence:** after clean construction, assigning
`metadata["execution"] = {"status": "failed", "ordinal": 3,
"deadline_at": "2026-10-23T00:00:00Z"}` and calling `NodeTemplate.instantiate()`
currently copies that record into the Node. Mutating an embedded Node before
`GraphTemplate.instantiate(project_id="p")` does likewise. Executed with
`uv run python` at the inspection SHA. This is a direct public API boundary
finding, not proof that a shipped consumer persists or executes it; establish
that reachability before selecting an integration repair. See
`definitions.py:485-496,571-617`. Existing persist-time rejection tests pass.

**Acceptance:**
- Both template kinds refuse or separately project nested execution records,
  runtime identity, terminal/retry/deadline/cancellation evidence at each
  supported boundary, including mutation immediately before save/instantiate.
  Graph embedded Nodes and execution→template adapters obey the same rule.
- HTTP `expected_response.status=200`, output schema `status`, scheduled
  `deadline_at` and documented reusable defaults still work. Context-sensitive
  runtime fragments have explicit owner-approved handling; do not claim the
  current status-plus-evidence predicate proves arbitrary fragment exclusion.
- Real execution always mints Run/NodeRun/Attempt/Invocation identity; saved
  fields cannot supply it. Fresh object identities keep exact source provenance.
- Historical valid versions reconstruct canonical-byte-equivalent definitions
  and hashes in memory/SQLite/PG. Already stored runtime-bearing rows receive a
  repeatable, non-silent owner-approved disposition; never rewrite old hashes.
- Detector-disable mutation makes the negative suite fail. Cover create/update,
  save, persist, reconstruct and instantiate with positive definition fixtures,
  not only enum synchronization or AC decorators.
- Keep exact version pinning, T@1 addressability after T@2, source provenance,
  candidate non-executability and explicit policy-gated audited promotion.

**Tests/evidence seam:** core `graph/test_template_runtime_exclusion.py`,
`test_template_runtime_record_shape.py`, `test_node_template_store.py`,
`test_template_store.py`, `test_template_adapter.py`, and
`test_graph_definitions.py` (which sits at `tests/`, not `tests/graph/`).
Do not build an Evolve/RSI→template bridge or activate learning to certify R14's
existing template-layer candidate contract.

## 7. Certify canonical ownership and reusable definitions end to end

**Slug:** `canonical-ownership-acceptance` · **P1** · **Owner:** #12 coordinating
#37/#38/#39/#40/#556, not a new implementation authority.
**Depends on:** slices 1–6 and consumed external-owner race evidence.

**Scope:** produce the final exact-revision acceptance matrix and correct stale
convergence documentation only from executed evidence. Repair any discovered
behavioral gap under its existing slice owner rather than declaring closure.

**Acceptance:**
- Map **every** direct-child criterion and relevant nested criterion to final
  merged SHA, reachable caller, backend, exact test name, command/result and
  negative/race/restart evidence. Keep unproved rows explicitly UNVERIFIED.
- Matrix includes hierarchy SPEC-081226-9944 AC-1..9, Project
  SPEC-081426-b1d3 AC-1..15, Persona SPEC-081226-e626 AC-1..9 (reconciled with
  accepted surface deferral), and template SPEC-081226-bb3a R1..R14/AC-1..12.
  Preserve already delivered retries/child-Run isolation/lifecycle fitness
  evidence by reference to their canonical execution owners, not a new engine.
- Through real Hive/server/Turing compositions, one Workspace identity and
  membership/Root survive separate processes; unauthorized stale admission
  fails; a Workspace-wide template instantiates independently into two legal
  Projects while historical Run scope and exact template provenance stay fixed.
- Memory/SQLite conformance and real PostgreSQL negative, race, migration and
  process-restart legs execute. `MAISTRO_REQUIRE_PG_LEGS=1` guards required PG
  jobs; skips are never passing evidence. Pool replacement alone is not a
  multiprocess restart claim. Migration tests use isolated disposable databases.
- Run focused package suites, ruff and relevant CI-exact architectural,
  import, retirement, convergence and acceptance gates. Never change grants,
  ledgers, ceilings or markers merely to make a gate green. Any added tests need
  an `inventory-delta:` note under `docs/testing/inventory-notes/`.

## Validation performed for this plan

- `uv sync --locked --extra dev` succeeded.
- `uv run pytest packages/maistro-core/tests/projects/test_create_root_workspace_fence.py packages/maistro-core/tests/tasks/test_workspace_routing.py packages/maistro-core/tests/workspaces/test_workspace_tombstones.py packages/maistro-core/tests/graph/test_template_runtime_record_shape.py -x -q`:
  **93 passed, 12 skipped** (PostgreSQL variants, no DSN). This supports preserving
  existing memory/SQLite behavior, not full epic acceptance.
- Executed the direct instantiate-mutation probes described in slice 6 for both
  template kinds. No product or test file was changed.
- `uv run ruff check .`, `uv run ruff format --check .` and
  `uv run python scripts/check-doc-links.py` passed (zero broken relative links).
  Inline JSON/Markdown validation confirmed seven unique exact-schema items,
  matching slice sections/dependencies/acceptance, and no product/test changes.
  No tests were added, so no inventory delta is required for this plan.
- Driver `check-*.log` files were absent from the supplied job directory.
  PostgreSQL races, full cross-client routes and full epic acceptance remain
  **UNVERIFIED** here and are deliverables of the slices, not claims of this plan.

## Re-verification 2026-12-11 (independent, post prior provider-failure rounds)

- All prior claims reproduced at `a08c78faaa`: ruff check/format clean,
  `check-doc-links.py` zero broken links, the four-suite pytest sample again
  **93 passed, 12 skipped**, and both slice 6 instantiate-mutation probes
  reproduced (NodeTemplate metadata mutation; embedded-Node mutation before
  `GraphTemplate.instantiate`).
- Every external `#N` reference audited against the frozen
  `dispatch-context.json` (163 sources, 87 epic comments, timeline, 13 linked
  PRs). `#753`/`#2209` are grounded in the epic body verbatim; one cited issue
  (1845) appeared nowhere in the evidence and was removed, replaced by the
  grounded `admitter_for` anchor.
- Corrected slice 6's seam path: `test_graph_definitions.py` lives at
  `packages/maistro-core/tests/test_graph_definitions.py`, not `tests/graph/`.
  JSON re-validated against the seed contract (7 items, exact keys, P0-P3).
- Synced branch with `origin/develop` (`444e6f4a5d`; resolved `ATTEMPT-RETRO.md`
  add/add conflict in place; zero product-code/test/ADR diff vs `47fe63e702`)
  and independently re-verified at the merged tree: all 9 doc links, 7 ADR
  statuses, 10 code-anchor line ranges, 17 test-seam paths and 20 `#N` refs
  grounded against the 171-source `dispatch-context.json` (95 issue comments;
  8 newer entries are automated progress/retro posts with no scope changes);
  `ruff check`/`format --check`, `check-doc-links.py`,
  `check-backlog-consistency.py`, `check-adr-index.py` clean; 4-suite pytest
  **93 passed, 12 skipped**; both slice 6 instantiate-mutation probes
  reproduced.
