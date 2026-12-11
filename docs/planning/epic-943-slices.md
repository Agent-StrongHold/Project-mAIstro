# Epic #943 (M9-F) — Slice plan: installable domain, Graph, Persona, and UI packs

Status: plan (dispatch lane `auto-943-943-decomposition`). Authored at head `4cbbf425fa`
(2026-11-29, merged via PR #2581); **re-verified line-by-line against the code at head
`47fe63e702` on 2026-12-11** — the deltas that re-verification produced are listed in
*What moved since the 2026-11-29 baseline* below, and the evidence table carries both heads.

Epic: **[EPIC M9-F] Support installable domain, Graph, Persona, and UI packs without new
product identities** (#943, milestone M9 — Governed extensible platform, parent initiative
#937). This document decomposes the epic into independently landable slices. The machine
readable companion is [`epic-943-slices.json`](epic-943-slices.json) — a JSON array whose
items are exactly `{"slug","title","p"}` with `p` ∈ `P0|P1|P2|P3` — and it is unchanged from
the merged plan: re-verification confirmed all six slices still describe unlanded work, so no
slug, title, or priority was churned. The supervisor seeds those items into the backlog and
the owner reviews them. Nothing here changes gates, ownership, or policy.

## Why the epic is still open

The epic's three direct children are closed and their lanes merged, and PR #2095 landed the
installable pack contract at the epic level. The epic was then **reopened** (closeout audit,
2026-10-24): *"its referenced child issues include open items — the initiative is not
complete."* Reading the code rather than the lane verdicts, the reopen is justified by a
structural gap, not by tracker hygiene alone:

- The **installable** pack contract (#966, `maistro.extensions.packs`) and the
  **Workspace-scoped** pack lifecycle (#968, `maistro_design.packs.lifecycle`) were built on
  two different pack identities and were never bridged. The lifecycle is bound to the in-repo
  #793 registry whose `PackId` is a **closed eight-member enum** — `product`, `game`, `book`
  plus the M7-A15 open cohort `website`, `novel`, `training_program`, `interactive`,
  `small_business` (#1614) — `packages/maistro-design/src/maistro_design/packs/types.py:160`,
  and every lifecycle seam is typed on it: `PackLifecycleService.record/enable_pack/
  require_enabled` (`service.py:99`, `service.py:116`, `service.py:447`) and
  `PackLifecycleStore.get_record` (`lifecycle.py:483`). So an out-of-tree pack cannot be
  enabled per Workspace *without a core edit* — the exact thing the epic forbids.
- That gap is no longer theoretical. Since this plan was first merged, five more domain packs
  landed **through the documented extension rule** — "adding a pack means adding one member
  here and one YAML manifest under `maistro_design/packs/manifests/`" (`types.py:163-167`),
  with `PackRegistry.builtin()` iterating the enum rather than the directory so a manifest
  without a member is a loud `PackManifestError` (`registry.py:71-92`). Eight shipped packs
  now sit in `packages/`, and `docs/extensions/README.md:48-52` records them as the in-repo
  defaults. Every one of them needed a core edit to exist; #966's installable manifest is the
  contract that was supposed to remove that need, and nothing bridges the two.
- None of the M9-F surfaces (`InstallablePackRegistry`, `UiProjectionService`,
  `PackLifecycleService`) is reachable from any production HTTP route. They are library
  contracts with strong unit tests, not product behaviour.
- Both durability seams are in-memory references; the Gate E lifecycle proof explicitly
  declines to claim the domain/UI families.

The epic body's child checkboxes (`- [ ] #966/#967/#968`) are also stale — all three are
closed. That is a tracker correction for the owner; it is not addressed by this plan.

## Evidence baseline (executed at head `4cbbf425` and `ae1fe8ffec`, 2026-11-29; every row
**re-executed green at head `47fe63e702`, 2026-12-11**)

| Check | Command | Result (re-executed at `47fe63e702`) |
|---|---|---|
| #966 pack contracts + #967 UI components | `uv run pytest packages/maistro-core/tests/extensions/test_pack_contracts.py packages/maistro-core/tests/extensions/test_ui_components.py -q` | **207 passed** (unchanged) |
| #968 lifecycle + in-repo packs | `uv run pytest packages/maistro-design/tests/test_pack_lifecycle.py packages/maistro-design/tests/test_packs.py -q` | **141 passed** = 37 (`test_pack_lifecycle.py`) + 104 (`test_packs.py`). This row read **96 passed** at `ae1fe8ffec`: the #1614 cohort grew the registry suite, not the lifecycle suite — the lifecycle file's 37 tests are the same ones S1 must keep green |
| Lifecycle audit surface | `grep -c "async def test" packages/maistro-design/tests/test_pack_lifecycle.py` | 37 tests across `TestSamePackEnabledHereDisabledThere` (`:134`), `TestUpgradePreservesHistoricalRevisions` (`:296`), `TestTransitionsAreAuditedAtomicAndRestartSafe` (`:709`) incl. `test_stale_write_loses_the_compare_and_set` (`:746`) |
| Out-of-tree id refused by the lifecycle's identity | `PackId("acme.sprint")` | `ValueError: 'acme.sprint' is not a valid PackId` (unchanged) |
| `PackId` cardinality | `len(list(PackId))` | **8** — was 3 when this plan was authored; see *Why the epic is still open* |
| Installable registry disable scope | `inspect.signature(InstallablePackRegistry.disable)` | `(self, pack_id: str, *, version: str \| None = None, note: str = '')` — **no `workspace_id`** (unchanged, `packs.py:1316`) |
| Installable registry lifecycle vocabulary | `hasattr(InstallablePackRegistry, m)` for `upgrade`, `remove`, `configure`, `preflight_upgrade`, `transitions` | **all absent** (unchanged) |
| Production wiring | `grep -rn 'extensions\.packs\|extensions\.ui\|InstallablePackRegistry\|UiProjectionService\|PackLifecycleService' packages/maistro-server/src packages/hive-conductor` | **no wiring.** (2026-12-11: the previously quoted pattern `extensions\.(packs\|ui)` used un-escaped basic-regex parens, so it matched literal `(packs`/`ui)` and reproduced **zero** hits when re-executed; the paren-free form above is the one that produces the result claimed here.) At `47fe63e702` the pattern yields exactly one hit and it is prose: a docstring cross-reference to `maistro.extensions.ui`'s `GOVERNED_ROUTES` in `packages/hive-conductor/backend/services/module_registry.py:194`. The only real consumer of any pack surface is still `PackRegistry.builtin()` for the in-repo Design Studio selector list — `hive-conductor/backend/routes/design.py:370`, same line as the baseline |
| Gate E claims nothing about packs | `grep -n "stated above, not claimed" docs/extensions/lifecycle-proof.md` | `:105` — "the provider/Agent-Graph/domain-UI families' own canonical routing remains with M9-D/M9-E (stated above, not claimed)"; the `canonical-truth-boundary` stage is `scripts/extension_lifecycle_proof.py:1948` |

## What moved since the 2026-11-29 baseline (2026-12-11 re-verification)

Develop advanced `efa17c26dd` (this plan's own merge, #2581) `→ 47fe63e702`: 131 commits, 80 of
them touching `packages/`; 17 touch the pack / extension / proof-script / ADR paths this plan
cites. None of them is M9-F slice work: no ADR in `docs/adr/` mentions M9-F (grep, 0 files),
`InMemoryPackLifecycleStore` remains the only implementor of `PackLifecycleStore`
(`lifecycle.py:402`, `:449`; the 505-line module ships no durable implementor), and
`maistro_server/main.py` mounts no pack router. `ae1fe8ffec` — the verification head the
original plan quoted — is **not** an ancestor of this head, which is why the baseline is
restated and re-executed here rather than inherited. What *did* change, and
what this plan therefore corrects:

| Change at `47fe63e702` | Commit / PR | Effect on this plan |
|---|---|---|
| M7-A15 open cohort: five new domain packs (`website`, `novel`, `training_program`, `interactive`, `small_business`) + manifests + `PackId` members | #2592, #2616 (#1614, #783) | S1's target set is **eight** in-repo packs, not three; the cohort is a live demonstration of the enum-is-the-extension-point cost S1 removes. Design baseline row is 141, not 96 |
| Workspace module registry with a closed `GOVERNED_SEAMS` table (`module_registry.py`) | #2662 (issue #2552 / contract #2551), extended by #2738 | S4 gains a host-side precedent it did not have: pack UI projections resolve through `GOVERNED_SEAMS`, not a new table (see S4 scope) |
| Extension attribution propagated through tool/connector/Agent delegation seams; `extensions/attribution.py` (M9-I1, #976) already carries name/version/**publisher**/digests next to canonical `Workspace / Run / NodeRun / Attempt` identity | #2593 | S5 gains a canonical carrier for pack origin instead of inventing one: the attribution payload already holds publisher+version+digest and is already attached to Run/NodeRun identities; noted in S5 scope |
| `ExecuteBackend` gained one member, `foreign_harness` | #2592 (recording the #1613 M1-D landing) | No slice impact: `ExecuteBackend` is a binding vocabulary onto canonical executors (`types.py:184-204` — "no pack may be named after a backend"), explicitly *not* a pack identity; it reinforces A2, so S6's ADR cites it |
| `types.py` module docstring now records the extension rule against **ADR-092926-7a01 / SPEC-093026-7a90** (both Proposed) and a **recorded `novel` identity decision** superseding #985's "never `pack_id: novel`" restriction | #2592, #2616 | S6's ADR must reconcile with that ADR and that precedent: M9-F generalises out-of-tree what this rule already licenses in-tree, and "no new product identity" now has a documented case study (five packs, zero new package identities) to cite |

## Epic acceptance → current evidence → owning slice

| # | Epic acceptance criterion | Status today | Closed by |
|---|---|---|---|
| A1 | ≥2 distinct domain packs install into the same MAIstro instance without core edits | Library-proven side-by-side (`TestSideBySideInstall`); **not** reachable from a running instance; registry is process-lifetime | S1, S3, S4 |
| A2 | Packs create/use canonical Goal/Graph/Persona/Rubric objects, not private equivalents | Proven (`instantiate_*_asset`, `TestCanonicalIdentityWins`, `TestNoPrivateAuthority`) | — (regression-guarded by S6) |
| A3 | UI extensions project canonical state and cannot invent terminal/execution truth | Proven as a contract (`test_completion_is_not_expressible_as_a_ui_action`); **not** wired to a server seam or an A2UI surface | S4 |
| A4 | Pack enable/disable is Workspace-scoped and auditable | Proven for in-repo enum members only — and in practice for the two the lifecycle suite exercises, `PackId.PRODUCT` / `PackId.BOOK`, out of the eight that ship today; **unmet for out-of-tree packs** (identity gap above); store is in-memory | S1, S3, S4 |
| A5 | Pack upgrades preserve version lineage and fail explicitly on incompatible object/schema changes | Proven for in-repo `DomainPack` releases (`TestUpgradePreservesHistoricalRevisions`); no upgrade path for installable `PackManifest` assets; no asset-level schema diff | S2 |
| A6 | A pack can be removed without corrupting historical Runs or artifacts | Proven for in-repo packs at the template/catalog value level; nothing pins installable-pack provenance onto Run/artifact lineage | S5 |

## Governing decisions (reconciliation)

Accepted ADRs override conflicting issue text; the slices are shaped to comply:

- **ADR-100526-9c55** (contract versioning is host-enforced metadata): pack upgrade
  compatibility uses the two existing evaluators, in `negotiate()`'s order: the contract gate
  (`maistro.extensions.compat.negotiate` over the pack's contract metadata — `CONTRACT_VERSION`
  range, required/optional features) short-circuits first; only then does
  `maistro.extensions.compatibility.evaluate_compatibility` (via `packs.evaluate_pack_compatibility`
  over `packs.pack_extension_view`) resolve API major versions and dependencies. S2 adds an
  **asset-schema** diff on top of those verdicts; it introduces no second resolver and no private
  compatibility axis.
- **ADR-070426-3a1f** (A2UI declarative UI): UI pack components are declarative data rendered
  client-side; the server owns state. S4 routes `UiProjectionService.dispatch` through the
  canonical seams it already pins (`GOVERNED_ROUTES`) and never widens that vocabulary by
  configuration.
- **ADR-093026-7a90** (Proposed, principle 3: "domain packs select shape; they are not
  identities"): S1 generalises pack identity to a publisher-namespaced *selector*; it mints no
  Goal/Run/Workspace identity and adds no product identity.
- **Canonical execution model** (`Goal -> Graph -> Run -> NodeRun -> Attempt`): no slice adds a
  scheduler, executor, Goal/Persona/Rubric store, event authority, or authorization path. The
  `extensions/` package boundary pinned by `scripts/extension_lifecycle_proof.py`
  (`canonical-truth-boundary`) — no `maistro.runs` / `maistro.goals` import, only
  `maistro.graph.definitions` — stays in force; S5 therefore records provenance **on** canonical
  records through their existing stores, never from inside `maistro/extensions`.

## Slices (dependency order)

```
S1 pack-lifecycle-installable-identity        (P1)  <- keystone; unblocks A4/A1
├─► S2 pack-upgrade-lineage-schema-preflight  (P2)
├─► S3 pack-lifecycle-durable-store           (P2)
│     └─► S4 pack-governed-http-surface       (P2)  <- also needs S1
└─► S5 pack-removal-historical-provenance     (P2)
S2,S3,S4,S5 ──► S6 m9f-adr-and-two-pack-proof (P2)
```

S1 has no unlanded dependency: it composes #966 and #968 exactly as shipped. S2, S3, and S5
are independent of one another and may run in parallel once S1 lands. S4 needs S1 + S3. S6
closes the epic and must land last.

---

### S1 — `pack-lifecycle-installable-identity` (P1)

**Closed by:** #966 + #968 as shipped, unbridged. **Depends on:** nothing unlanded.

**Scope**
- Generalise the lifecycle's pack identity from the closed `PackId` enum to a
  publisher-namespaced pack identity (`publisher` + `pack_id`, the shape
  `maistro.extensions.packs.PackManifest` already carries — `packs.py:681-700`), keeping the
  eight shipped packs (`types.py:160`) as the default members so existing callers and tests are
  unchanged. The #793/#1614 rule ("one member here + one YAML manifest", `types.py:163-167`,
  enforced by `PackRegistry.builtin()` iterating the enum, `registry.py:71-92`) stays valid for
  *in-repo* packs: S1 opens a second, out-of-tree admission path beside it rather than
  replacing it.
- Let `PackLifecycleService` resolve a pack from either source: the in-repo `PackRegistry`
  (today's path) or an `InstallablePackRegistry` record, snapshotting the **installable**
  manifest by its digest-addressed `source_sha256` exactly as it snapshots in-repo packs today.
- `enable_pack` / `disable_pack` / `configure_pack` / `remove_pack` keyed on
  `(workspace_id, publisher/pack_id)`; `InstallablePackRegistry.disable` stays the registry-wide
  use gate it documents itself as, and the Workspace record becomes the *activation* truth a new
  Goal/Graph/Persona/Rubric instantiation must consult.
- Keep the `extensions/` import boundary intact: identity lives in `maistro_design.packs`
  (or a shared identity module both import); `maistro.extensions` must not import
  `maistro_design`.

**Acceptance**
- An out-of-tree pack with id `acme.sprint` from `inspect_pack_manifest` can be enabled in
  Workspace A and is `DISABLED`/absent in Workspace B, with one `PackTransition` appended per
  operation — the same assertions `TestSamePackEnabledHereDisabledThere` makes today, now over
  an installable manifest.
- Enabling the same installable pack in Workspace A does not change its record in B, the
  installable registry's records, or the manifest snapshot (`source_sha256` identical before
  and after).
- `PackId("acme.sprint")`-style ids are accepted by the lifecycle without any edit to an enum
  in `maistro_design/packs/types.py` — the test constructs the id from manifest bytes.
- All 207 core and 141 design baseline tests above still pass unchanged in their assertions —
  in particular the 37 lifecycle tests, which are the behaviour S1 must not alter.

---

### S2 — `pack-upgrade-lineage-schema-preflight` (P2)

**Closes epic criterion A5 for installable packs.** **Depends on:** S1.

**Scope**
- Asset-level upgrade preflight for installable packs: compare the activated and target
  releases' asset-id sets per kind, then for every `(asset_id)` present in both releases, diff
  the canonical payload (Graph nodes/edges/entry, Persona surfaces, Rubric dimensions/scales/
  veto ids) and classify the change.
- Additive changes (new asset, new optional dimension, new node) are **compatible**; removals,
  renames, scale-type changes (`numeric`↔`pass_fail`), and dropped veto dimensions are
  **incompatible** and block with `PackUpgradeBlocked` naming the pack, asset id, and the exact
  incompatible change.
- Run `compat.negotiate` first (ADR-100526-9c55); an incompatible *contract* verdict
  (contract range or feature gate) short-circuits before the asset diff and before API/dependency
  resolution, mirroring `negotiate()`'s own ordering. Only on a compatible/degraded verdict does
  `evaluate_pack_compatibility` resolve API majors and dependencies; both verdicts gate the asset
  diff.
- Record the lineage `(from_version → to_version, preflight digest, actor)` on the Workspace
  record's transition; an unupgraded Workspace keeps materialising its activated release
  (the existing snapshot invariant, extended to installable manifests).

**Acceptance**
- Upgrade `acme.sprint 1.0.0 → 1.1.0` adding a Rubric dimension succeeds and appends one
  audited transition carrying both versions.
- Upgrade `1.1.0 → 2.0.0` removing a dimension is refused with `PackUpgradeBlocked` whose
  message names the asset id and the removed dimension; the Workspace record, snapshot digest,
  and transition count are unchanged after the refusal.
- Upgrade `1.0.0 → 2.0.0` whose contract range excludes the host's `CONTRACT_VERSION` is refused
  by `compat.negotiate` **before** any asset diff runs (assert via a spy/double that the diff is
  never invoked); a same-major contract-floor exclusion is refused by the same gate.
- Upgrade `1.0.0 → 2.0.0` declaring an `api_version` whose major the host's platform API version
  excludes is refused by `evaluate_pack_compatibility` before any asset diff runs.
- Upgrade `1.0.0 → 2.0.0` removing an entire Graph asset is refused with `PackUpgradeBlocked`
  naming the absent asset id (caught by the asset-id set comparison, not the payload diff);
  the Workspace record, snapshot digest, and transition count are unchanged after the refusal.
- An object instantiated from the 1.0.0 release keeps `PackProvenance(version="1.0.0")` after
  the Workspace upgrades; no store write touches it.

---

### S3 — `pack-lifecycle-durable-store` (P2)

**Closes the "auditable"/durable half of epic criterion A4 and the Gate E restart gap.**
**Depends on:** S1.

**Scope**
- A durable `PackLifecycleStore` (SQLite first, following the M9-B2 `sqlite_store.py` pattern;
  Postgres table via Alembic if the server wiring in S4 requires it) implementing the existing
  protocol unchanged: `commit` stays the single atomicity + compare-and-set seam.
- Durable installable-pack install records: `InstallablePackRegistry` records persist across
  process restart with their manifest snapshot digest; identical bytes replay idempotently, a
  same-`(pack_id, version)` install with different bytes still raises `PackIdentityConflict`
  after a restart.
- Migrations are append-only; `REMOVED` tombstones are rows, never deletes.

**Acceptance**
- Build a service over a file-backed store, enable/configure/disable a pack, construct a
  **new** service instance over the same store, and observe identical records, configuration,
  and the full transition trail (`TestTransitionsAreAuditedAtomicAndRestartSafe`'s assertions,
  over the durable store).
- `test_stale_write_loses_the_compare_and_set` passes against the durable store: a disable
  racing a removal loses the CAS and the `REMOVED` tombstone survives.
- Two `InstallablePackRegistry` instances opened over the same store see the same installed
  records after restart, and a conflicting re-install is refused from the persisted digest.
- A store-conformance suite (the `*_store_conformance.py` pattern already used for M9-B2
  install/health stores) runs the same contract against the in-memory and SQLite stores.

---

### S4 — `pack-governed-http-surface` (P2)

**Makes A1 a statement about a running MAIstro instance; closes A3 and the server-side half of
A4.** **Depends on:** S1, S3.

**Scope**
- **Extend the governed router that already exists — do not open a second one.**
  `packages/maistro-server/src/maistro_server/api/extensions.py` (1495 lines, `prefix="/extensions"`)
  already ships the M9-B2/B3/G3 activation surface for extensions: `POST /inspections`,
  `POST /installations/{id}/authorization`, `POST /installations/{id}/installation`,
  `/pin`, `/unpin`, `/resume`, `/remove`, `GET /installations/{id}/transitions`, `POST /disable`,
  `POST /rollback`, plus org/Workspace policy, `GET /health`, `/usage`, `/state` routes — all
  wired through `api.auth.RequireAuth`, `api.workspace_access` scope checks
  (`_require_scope_authority`), a server-derived `_actor(auth)`, and a single typed
  `_http_error(exc)` mapper. `api/catalog.py` adds the read-only discovery side. S4 puts the pack
  lifecycle **beside that module using its seams** (same dependency stack, same error mapping,
  same actor rule), so "no new authorization path" is satisfied structurally, not by assertion.
- `maistro-server` routes for the Workspace-scoped pack lifecycle: list available/installed
  packs (both in-repo and installable), `enable`, `disable`, `configure`, `preflight-upgrade`,
  `upgrade`, `remove`, and `transitions` (audit read). Every mutating route requires the
  canonical Workspace permission and records `actor` from the authenticated principal — never
  from the request body. Route-contract and permission-matrix gates
  (`scripts/check-api-route-contracts.py`, `scripts/check-conductor-permission-matrix.py`,
  `scripts/check-frontend-api-routes.py`) must pass without exemptions.
- Pack asset instantiation routes call the canonical stores the caller already owns
  (`GraphTemplate`, Persona, Rubric) **through the lifecycle's `require_enabled` gate**, so a
  disabled pack blocks new use server-side.
- UI extension surface: `UiProjectionService.render` (`extensions/ui.py:1369`) reads canonical
  snapshots via the host and returns rendered components + CSP + `ComponentProvenance`;
  `dispatch` (`ui.py:1513`) re-runs availability server-side and forwards only to
  `GOVERNED_ROUTES` (`ui.py:296`). No route exists that marks a Run or Goal complete from a UI
  action.
- Host-side seam: the Workspace module registry that landed after this plan's first pass —
  `packages/hive-conductor/backend/services/module_registry.py` — holds its own closed
  `GOVERNED_SEAMS` table (`:208`) whose `GovernedSeam` docstring explicitly takes its posture
  from `maistro.extensions.ui`'s `GOVERNED_ROUTES` — "widening the vocabulary is a reviewed code
  change, mirroring ``maistro.extensions.ui``'s ``GOVERNED_ROUTES`` posture" (`:194`) — and whose
  module docstring states the same rule S4 must honour: descriptors carry *names*, never
  endpoints, and "the registry adds *addressing*, never a second authorization path". If a pack's
  UI projection surfaces as
  a Workspace module, its actions resolve through that table; S4 adds no parallel seam table
  and widens neither `GOVERNED_SEAMS` nor `GOVERNED_ROUTES`.
- API versioning per **ADR-076**; the client (hive-conductor) consumes the new routes without
  becoming a source of truth.

**Acceptance**
- Two packs from different publishers (`acme.sprint`, `globex.review`) and one UI extension
  install into one server instance via the governed path; `GET …/packs` lists all three with
  publisher/version/digest provenance. No file under `packages/` changed to admit them (the
  test builds them as scratch bytes, as `extension_lifecycle_proof.py` does).
- `POST …/workspaces/{A}/packs/{id}/enable`, then the same enable on B, then
  `…/{B}/packs/{id}/disable`: A can instantiate a Graph from the pack (200, canonical
  `GraphTemplate` id minted); B's new use after its disable is refused with the typed
  `PackNotEnabled`; `GET …/transitions` shows exactly the three audited rows with the
  server-derived actor — `[ENABLE]` on A's trail, `[ENABLE, DISABLE]` on B's. Disable
  requires an ENABLED record (`_require_state`), so B is activated before its disable,
  mirroring `TestSamePackEnabledHereDisabledThere.test_disabled_in_b_while_enabled_in_a`.
- With B never activated, any configure or disable of the pack against B is refused with the
  typed `PackNotEnabled` and appends no transition row.
- A UI component whose rendered metadata was tampered to `available: true` for a disabled pack
  is refused at `dispatch` (403/409-typed), and no route in the router accepts a Run/Goal
  status transition (assert by scanning the registered routes for the governed vocabulary).
- Every mutating route returns 401/403 without the Workspace permission, with the permission
  checked server-side even when the client omits it.

---

### S5 — `pack-removal-historical-provenance` (P2)

**Closes epic criterion A6 and the retention half of A2.** **Depends on:** S1.

**Scope**
- Provenance **already exists at instantiation time**; S5's job is carry-through, not invention.
  Today `PackProvenance` carries exactly `(pack_id, publisher, version, manifest_sha256)`
  (`extensions/packs.py:662-677`, rendered by `as_metadata()` as `pack.id` / `pack.publisher` /
  `pack.version` / `pack.manifest_sha256`), and the asset coordinates ride *beside* it: Graph
  instantiation adds `pack.asset_id` + `pack.asset_version` to `GraphTemplate.metadata`
  (`packs.py:1101-1103`), Persona instantiation sets `source_template_id =
  "pack:{pack_id}:{asset_id}"` + `source_template_version` +
  `extension_metadata["pack"]` (`packs.py:1136-1140`), and Rubric instantiation uses
  `ProvenanceOrigin.PACK` with all-or-nothing `publisher` / `pack_version` / digest detail
  fields (`ontology/rubric.py:58-64`, `:148-193`). Leave that shape alone: no slice edits
  `PackProvenance` in place of the missing work.
- The unmet half is **Run/artifact lineage**. `maistro.runs` has the right seam already —
  `Run.provenance: dict[str, Any]` (`runs/model.py:365`) and `NodeRun.provenance` (`:547`,
  documented as "durable key/value provenance recorded beside the lifecycle evidence") — and it
  is a written-to channel, not a dormant one: `maistro_canvas/canvas/canonical_execution.py:190-200`
  stamps canvas origin there, `api/a2a.py:106` stamps delegation context, and
  `maistro_design/creative_graph.py:300-316` stamps a `goal_run_evidence` block including
  `provenance["graph_template"] = plan.template_ref`, which `hive-conductor/backend/services/
  dag_run_inspection.py:157-186` then projects back out for readability (#775). **No pack key is
  ever written there today** (the only `"pack.*"` producers are `extensions/packs.py:673-676` and
  `maistro_design/packs/graphs.py:45`, both on canonical-object metadata, not Run lineage), and
  `GraphSnapshot` is `extra="forbid", frozen=True` (`runs/model.py:295-306`) so provenance cannot
  ride the snapshot. S5's scope is therefore narrow and fully precedented: stamp the existing
  `pack.*` metadata keys onto the Run through the same `provenance` block `creative_graph` uses,
  extend the inspection projection's key tuple, and keep the `Goal -> Graph -> Run` chain intact
  — no new store, no `maistro/extensions` → `maistro.runs` import, no new field.
- Reuse the M9-I1 carrier rather than minting pack-specific Run keys. A pack already **is** an
  extension view — `packs.pack_extension_view(manifest)` returns an `ExtensionManifest`
  (`extensions/packs.py:1027`) — and `ExtensionAttribution` already holds exactly the identity in
  question: `(extension_id, version, publisher, package_sha256, manifest_sha256)`
  (`capabilities/providers/extension_attribution.py:128-205`), built from install records by
  `attribution_from_install_record` / `attribution_from_governed_install`
  (`extensions/attribution.py:60-105`), whose `manifest_sha256` is the same
  `PackManifest.source_sha256` the pack identity keys on (`packs.py:700`). It is already designed
  to ride beside `Workspace / Run / NodeRun / Attempt / Invocation` and into
  `EventEnvelope.provenance` without entering the correlation namespace
  (`extensions/attribution.py:6-24`). S5 maps a `PackInstallRecord` to that payload and stamps
  it; it adds no new carrier, no new field, and no second provenance vocabulary.
- Removal: run owned-asset cleanup (Workspace overrides, activation record) **before** the
  tombstone commit; never cascade into instantiated objects, Run rows, or artifact bytes.
- Historical readability: a Run whose Graph came from a since-removed pack still resolves the
  exact manifest digest it was instantiated from (snapshot retained on the tombstone).

**Acceptance**
- Instantiate → persist → run → remove the pack: the Run row, its `NodeRun`/`Attempt` history,
  and the artifact remain byte-identical before and after removal; the Run still resolves its
  Graph template and the pack provenance (publisher, version, digest) via the tombstone — read
  back through the same projection path `dag_run_inspection` uses, not a pack-specific endpoint.
- Disabling (not removing) blocks a *new* Goal from selecting the pack's Graph while an
  in-flight Run continues to completion untouched.
- A removal that fails mid-cleanup leaves no tombstone and no partial state (the single
  `commit` seam is the only write).
- The Gate E `canonical-truth-boundary` scan still passes (no new forbidden import under
  `maistro/extensions`).

---

### S6 — `m9f-adr-and-two-pack-proof` (P2)

**Closes the epic.** **Depends on:** S2, S3, S4, S5.

**Scope**
- One ADR for M9-F: installable pack identity as a selector, pack contracts over canonical
  objects, UI projection without terminal truth, Workspace-scoped auditable lifecycle, upgrade
  lineage and schema preflight — with `ac-modules` mapped to the modules and tests above,
  `related:` ADR-100526-9c55 / ADR-070426-3a1f / ADR-093026-7a90 / ADR-092926-7a01, and
  `implements: [#966, #967, #968]`. It must state how in-repo enum membership (#793/#1614) and
  out-of-tree publisher-namespaced identity coexist under one registry, because ADR-092926-7a01
  (Proposed) already licenses the former.
- Extend `scripts/extension_lifecycle_proof.py` (Gate E, epic #937) so the domain-pack and
  UI-extension families move from "stated above, not claimed" to a claimed stage, and update
  `docs/extensions/lifecycle-proof.md` accordingly.
- Authoring docs: extend the domain-pack section that already exists in
  `docs/extensions/README.md:26-53` with the installable lifecycle (S1–S5), and add a
  pack/UI-extension authoring guide beside `tool-skill-contracts.md` naming the #793/#1614
  extension rule and the recorded `novel` supersession as the in-repo precedent.

**Acceptance**
- The proof installs two out-of-tree packs from different publishers plus one UI extension into
  a clean instance, enables one pack in Workspace A and disables it in B, exercises a governed
  UI action, upgrades one pack (compatible) and refuses one (incompatible), removes one pack,
  and asserts historical Runs/artifacts remain interpretable — all from scratch bytes, with no
  in-tree extension source.
- Every epic acceptance criterion A1–A6 maps to at least one executed assertion in the proof
  or a test named in the ADR's `tests:` block.
- `scripts/check-adr-*` / registry gates pass for the new ADR; the stale epic checkboxes are
  corrected by the owner when the epic is closed (out of scope for code).

## Out of scope (recorded, not silently dropped)

- Turing/Stronghold-specific pack flavours — downstream, per `BACKLOG.md` `sh-` rule.
- A public pack *marketplace* UI — that is M9-J (#948) public/private catalog work; S4 exposes
  only the governed lifecycle surface.
- Widening `GOVERNED_ROUTES` (UI action vocabulary) — a reviewed core change by design
  (`ui.py` docstring); no slice does it.
- Any new Goal/Run/Persona/Rubric store, executor, event bus, or authorization path.
