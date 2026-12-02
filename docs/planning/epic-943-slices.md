# Epic #943 (M9-F) — Slice plan: installable domain, Graph, Persona, and UI packs

Epic: **[EPIC M9-F] Support installable domain, Graph, Persona, and UI packs without new
product identities** (#943, milestone M9 — Governed extensible platform, parent initiative
#937). This document decomposes the epic into independently landable slices. The machine
readable companion is [`epic-943-slices.json`](epic-943-slices.json); the supervisor seeds
those items into the backlog and the owner reviews them. Nothing here changes gates,
ownership, or policy.

## Why the epic is still open

The epic's three direct children are closed and their lanes merged, and PR #2095 landed the
installable pack contract at the epic level. The epic was then **reopened** (closeout audit,
2026-10-24): *"its referenced child issues include open items — the initiative is not
complete."* Reading the code rather than the lane verdicts, the reopen is justified by a
structural gap, not by tracker hygiene alone:

- The **installable** pack contract (#966, `maistro.extensions.packs`) and the
  **Workspace-scoped** pack lifecycle (#968, `maistro_design.packs.lifecycle`) were built on
  two different pack identities and were never bridged. The lifecycle service is bound to the
  in-repo #793 registry whose `PackId` is a closed three-member enum, so an out-of-tree pack
  cannot be enabled per Workspace *without a core edit* — the exact thing the epic forbids.
- None of the M9-F surfaces (`InstallablePackRegistry`, `UiProjectionService`,
  `PackLifecycleService`) is reachable from any production HTTP route. They are library
  contracts with strong unit tests, not product behaviour.
- Both durability seams are in-memory references; the Gate E lifecycle proof explicitly
  declines to claim the domain/UI families.

The epic body's child checkboxes (`- [ ] #966/#967/#968`) are also stale — all three are
closed. That is a tracker correction for the owner; it is not addressed by this plan.

## Evidence baseline (executed at head `4cbbf425`, 2026-11-29; re-executed green at
`ae1fe8ffec`, 2026-11-29)

| Check | Command | Result |
|---|---|---|
| #966 pack contracts + #967 UI components | `uv run pytest packages/maistro-core/tests/extensions/test_pack_contracts.py packages/maistro-core/tests/extensions/test_ui_components.py -q` | **207 passed** |
| #968 lifecycle + #793 in-repo packs | `uv run pytest packages/maistro-design/tests/test_pack_lifecycle.py packages/maistro-design/tests/test_packs.py -q` | **96 passed** |
| Out-of-tree id refused by the lifecycle's identity | `PackId("acme.sprint")` | `ValueError: 'acme.sprint' is not a valid PackId` |
| Installable registry disable scope | `inspect.signature(InstallablePackRegistry.disable)` | `(pack_id, version, note)` — **no `workspace_id`** |
| Installable registry lifecycle vocabulary | `dir(InstallablePackRegistry)` | lacks `upgrade`, `remove`, `configure`, `preflight_upgrade`, `transitions` |
| Production wiring | `grep -rn 'extensions\.(packs\|ui)\|InstallablePackRegistry\|UiProjectionService\|PackLifecycleService' packages/maistro-server/src packages/hive-conductor` | **no matches** (only `PackRegistry.builtin()` for the in-repo selector list in `hive-conductor/backend/routes/design.py` — `design.py:370` at `ae1fe8ffec`) |

## Epic acceptance → current evidence → owning slice

| # | Epic acceptance criterion | Status today | Closed by |
|---|---|---|---|
| A1 | ≥2 distinct domain packs install into the same MAIstro instance without core edits | Library-proven side-by-side (`TestSideBySideInstall`); **not** reachable from a running instance; registry is process-lifetime | S1, S3, S4 |
| A2 | Packs create/use canonical Goal/Graph/Persona/Rubric objects, not private equivalents | Proven (`instantiate_*_asset`, `TestCanonicalIdentityWins`, `TestNoPrivateAuthority`) | — (regression-guarded by S6) |
| A3 | UI extensions project canonical state and cannot invent terminal/execution truth | Proven as a contract (`test_completion_is_not_expressible_as_a_ui_action`); **not** wired to a server seam or an A2UI surface | S4 |
| A4 | Pack enable/disable is Workspace-scoped and auditable | Proven for the three in-repo packs only; **unmet for out-of-tree packs** (identity gap above); store is in-memory | S1, S3, S4 |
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
  `maistro.extensions.packs.PackManifest` already carries), keeping the three in-repo packs as
  the default members so existing callers and tests are unchanged.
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
- All 207 core and 96 design baseline tests above still pass unchanged in their assertions.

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
- `maistro-server` routes for the Workspace-scoped pack lifecycle: list available/installed
  packs (both in-repo and installable), `enable`, `disable`, `configure`, `preflight-upgrade`,
  `upgrade`, `remove`, and `transitions` (audit read). Every mutating route requires the
  canonical Workspace permission and records `actor` from the authenticated principal — never
  from the request body.
- Pack asset instantiation routes call the canonical stores the caller already owns
  (`GraphTemplate`, Persona, Rubric) **through the lifecycle's `require_enabled` gate**, so a
  disabled pack blocks new use server-side.
- UI extension surface: `UiProjectionService.render` reads canonical snapshots via the host and
  returns rendered components + CSP + `ComponentProvenance`; `dispatch` re-runs availability
  server-side and forwards only to `GOVERNED_ROUTES`. No route exists that marks a Run or Goal
  complete from a UI action.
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
- Pin `PackProvenance` (publisher, pack id, pack version, asset id/version, manifest digest)
  onto the canonical records an instantiation creates — `GraphTemplate` metadata, Persona
  `extension_metadata`, Rubric `ProvenanceOrigin.PACK` — and carry it onto Run/artifact
  lineage through the **existing** canonical stores and the `Goal -> Graph -> Run` provenance
  chain (no new store, no `maistro/extensions` → `maistro.runs` import; the write happens where
  those records are already persisted).
- Removal: run owned-asset cleanup (Workspace overrides, activation record) **before** the
  tombstone commit; never cascade into instantiated objects, Run rows, or artifact bytes.
- Historical readability: a Run whose Graph came from a since-removed pack still resolves the
  exact manifest digest it was instantiated from (snapshot retained on the tombstone).

**Acceptance**
- Instantiate → persist → run → remove the pack: the Run row, its `NodeRun`/`Attempt` history,
  and the artifact remain byte-identical before and after removal; the Run still resolves its
  Graph template and the pack provenance (publisher, version, digest) via the tombstone.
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
  `related:` ADR-100526-9c55 / ADR-070426-3a1f / ADR-093026-7a90, and `implements: [#966, #967, #968]`.
- Extend `scripts/extension_lifecycle_proof.py` (Gate E, epic #937) so the domain-pack and
  UI-extension families move from "stated above, not claimed" to a claimed stage, and update
  `docs/extensions/lifecycle-proof.md` accordingly.
- Authoring docs: a pack/UI-extension authoring section in `docs/extensions/` alongside the
  tool/skill guide.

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
