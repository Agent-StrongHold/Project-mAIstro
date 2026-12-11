# EPIC M9-B slice plan — governed extension registry, discovery, signing, and install lifecycle (#939)

Planning artifact only. This file decomposes epic
[#939](https://github.com/Agent-StrongHold/Project-mAIstro/issues/939)
(initiative [#937](https://github.com/Agent-StrongHold/Project-mAIstro/issues/937),
milestone M9) into dispatchable slices; it changes no product code and closes no
issue. Machine-readable form: [`epic-939-slices.json`](epic-939-slices.json).

Baseline: `develop@47fe63e702418cf271e00f80511f27ace619173c`. This supersedes the
baseline of the first decomposition (PR #2582, merged as `e8e506f48c`, written at
`develop@2b02406d839a`); every claim below was re-checked against this head and
the "What changed" section at the end lists the corrections.

## Why the epic is open and what is already built

#939 was closed on 2026-10-23 and reopened on 2026-10-24 by the closeout-audit
correction (epic trackers close only when their child chain closes). Its three
original children are closed as fully solved and their machinery is in the tree:

- **B1 (#952, closed)** — publisher identity, signatures, digests, immutable
  install records: `maistro/extensions/identity.py`,
  `maistro/extensions/verify.py`
  (real Ed25519 at `verify.py:77`, digest-then-signature via
  `verify_package_bytes` `verify.py:40` / `verify_package_signature` `verify.py:54`,
  fail-closed), `store`/`sqlite_store` (durable registry twin:
  `ExtensionInstallStore` protocol `store.py:64`, `InMemoryExtensionInstallStore`
  `store.py:228`, `SqliteExtensionInstallStore` `sqlite_store.py:83`), `types`
  (`PublisherIdentity` `types.py:93`, `PackageIdentity` `types.py:110`,
  `ManifestSnapshot` `types.py:126`, `TrustEvidence` `types.py:153`).
- **B2 (#953, closed)** — inspect → authorize → install state machine with no
  pre-authorization code execution:
  `maistro/extensions/service.py` —
  `ExtensionInstallService` (`service.py:239`; `inspect:393`, `authorize:503`,
  `install:727`, `pin:1080`, `unpin:1127`, `disable:1164`, `resume:1212`,
  `rollback:1269`, `remove:1374`, `expire_abandoned:1479`), plus `preflight`,
  `authority`, `effective_authority`, `policy` (`TrustPolicy` `trust.py:18`), and
  the fail-closed `UnwiredExtensionLoader` (`service.py:184`, raising the typed
  `LoaderNotWiredError` `service.py:169`). HTTP surface:
  `maistro_server/api/extensions.py`.
- **B3 (#954, closed)** — post-install lifecycle with authority-delta
  reauthorization, proven by `scripts/extension_lifecycle_proof.py` (13 stages)
  and [docs/extensions/lifecycle-proof.md](../extensions/lifecycle-proof.md).
- Catalog protocol:
  `maistro/extensions/catalog_json.py`
  (signed, snapshot-digested documents — `signing_public_key` `catalog_json.py:103`,
  signature/digest re-anchoring `catalog_json.py:166-172`, per-entry package
  signature check `catalog_json.py:269`) and
  `maistro/extensions/catalog_service.py`
  (per-org private catalogs, #979: `CatalogStore` `catalog_service.py:31`,
  `InMemoryCatalogStore` `catalog_service.py:52`, `CatalogService` `:151`,
  `set_catalog` `:167` is the only write path) with a read-only HTTP surface:
  `maistro_server/api/catalog.py`
  exposes exactly three GET routes (`:41`, `:62`, `:73`).
- Owned-resource cleanup policy (the epic's "orphan cleanup") landed inside B3:
  `OwnedResourceJanitor` `service.py:199` runs before any removal transition and
  an aborting janitor leaves the record untouched; `RetainAllJanitor`
  `service.py:214` is the default (`test_post_install_lifecycle.py:741`).

### Executed evidence at this head (this lane, local run)

| Command | Outcome |
|---|---|
| `uv run python scripts/extension_lifecycle_proof.py --out <dir>` | `PROVED: 13/13 stages, 62/62 checks` |
| `uv run pytest packages/maistro-core/tests/extensions -q` | `1351 passed, 5 skipped` |
| `uv run pytest packages/maistro-server/tests/api/test_extensions_api.py …/test_extensions_policy_api.py …/test_catalog_api.py -q` | `54 passed` |

Environment caveat worth repeating for the next worker: a fresh worktree venv has
base deps only, and `test_reference_extension_registers_and_runs_out_of_tree`
fails with `ModuleNotFoundError: No module named 'reference_greeter'` until
`uv sync --locked --extra dev` installs the root dev extra (which carries
`reference-greeter`, `pyproject.toml:100`). That failure is the venv, not the tree.

## Epic acceptance criteria → reachable behavior today

| Epic #939 acceptance | Reachable production behavior | Status |
|---|---|---|
| unsigned/tampered packages fail closed per policy | `verify.py` digest+Ed25519, `trust.py:18` (empty allowlist trusts nobody) | proven (`catalog-integrity`, `denials` stages) |
| install never executes code before manifest/trust/compat checks | `inspect` `service.py:393` is manifest-only; activation re-crosses the loader seam only from live states | proven (`inspect`, `authorize-install`) |
| active version and publisher provenance queryable | `GET /active`, `GET /installations/{id}` in `api/extensions.py`; identity pinned on the record | proven in-process; **pointer restart survival open** → slice 1 |
| update cannot silently increase declared authority | authority-delta + frozen grant in `service.py` `authorize`/`install` | proven (`update-fence`) |
| disable/remove stop new use, preserve historical evidence | `clear_active` makes "no active version" structural (`store.py:354`); removal keeps record + trail | proven in-process; **open after restart** → slice 1 |
| every transition emits canonical auditable evidence | `append_transition`/`transitions_for` (`store.py:399`, `:401`) | proven in-process; durability of the trail → slice 1 |
| private org catalogs **+ optional public catalog** | `CatalogService` per-org only | private proven; **public seam does not exist** → slice 3 |
| registry/catalog protocol | `catalog_json` + `CatalogService` (in-memory store) | **publication is not durable** → slice 3 |
| publisher identity + signing | `identity`/`verify`/`store` | key **rotation** is refused, not flowized → slice 2 |

The reopen does not re-open B1–B3 work. What remains open are the boundaries
[lifecycle-proof.md declares itself](../extensions/lifecycle-proof.md) ("Honest
boundaries of this proof at its base commit", line 54: the public-catalog
contract "stays open"; activation-state restart durability is in-memory), plus
the governance gaps below. Do not re-implement landed machinery; each slice
extends the existing seams and must preserve the canonical
`Goal → Graph → Run → NodeRun → Attempt` model and the single server-side
authorization path.

## Slices (dependency order)

Dependency shape: **1 and 2 are independent roots**; 3 builds on 1's durable
pattern; 4 administers what 2 and 3 introduce; 5 re-proves the whole epic.
Dispatch order 1 → 2 → 3 → 4 → 5, with 2 parallelizable against 1.

### 1. `durable-lifecycle-state-store` (P1)

**Depends on:** nothing.

**Scope.** The lifecycle state store (`ExtensionStore` protocol — install
records, states, active pointers, the transition trail, `store.py:337`) has only
the process-lifetime `InMemoryExtensionStore` (`store.py:406`, self-described
"Process-lifetime implementation" at `store.py:407`); the container wires exactly
that (`container.py:2583`, pinned by `test_container_wiring.py:59`). The durable
registry twin (`SqliteExtensionInstallStore`) and the durable health twin
(`SqliteExtensionHealthStore` `sqlite_health_store.py:227`, wired in
`create_container` at `container.py:3783`) outlive activations, but #954's "lifecycle retries are
idempotent and crash/restart-safe" is only proven within one process, and
`lifecycle-proof.md` marks activation-pointer restart survival as an honest
boundary (lines 54-64, 83-87). Build the durable twin over the same
`ExtensionStore` protocol — states, active pointers, and the full transition
trail — mirroring the `SqliteExtensionInstallStore` posture: no new store
identity, no competing authority, no second protocol. Wire it in the container
with the in-memory store kept as the reference/test implementation, and keep the
health service reading the one store instance the install service owns
(`container.py:2594` synchronizes from `install.store` precisely so the canonical
record cannot fork).

**Acceptance criteria.**

1. After a simulated process restart against the durable store, install states,
   the active pointer, and the transition trail are intact, and
   `disable`/`remove` still prevent new use structurally (a cleared pointer, not
   a state an attacker must respect).
2. A lifecycle retry interrupted by restart completes idempotently: no duplicate
   install records, no authority beyond the frozen grant (`ArtifactMismatch`
   semantics unchanged).
3. The `ExtensionStore` protocol surface (`store.py:337-403`) is unchanged; both
   implementations pass one shared conformance suite; container wiring test
   updated; inventory note under `docs/testing/inventory-notes/`.
4. The deliberately unwired activation loader stays unwired at this layer:
   a container without a host-supplied loader must still fail closed with
   `LoaderNotWiredError`, never activate bytes it cannot vouch for.

### 2. `publisher-key-rotation` (P2)

**Depends on:** nothing (independent of slice 1).

**Scope.** Re-registering a publisher under a different signing key is refused
fail-closed, and both durable and in-memory registry paths share one gate:
`_ensure_same_key` (`store.py:217`, raising `PublisherKeyConflict` at
`store.py:220`) is used by `InMemoryExtensionInstallStore` (`store.py:240`) *and*
imported by `SqliteExtensionInstallStore` (`sqlite_store.py:40`, called at
`sqlite_store.py:107`). `types.py:65-72` states the rule and points at the flow
that does not exist yet: "key rotation is a lifecycle concern with its own
auditable flow, not a silent overwrite". Implement that governed flow as explicit
transitions on the publisher record — retire the old key, register the new key —
with actor/reason/timestamp evidence persisted alongside install transitions, in
**both** store implementations.

**Acceptance criteria.**

1. The rotation flow completes and emits canonical auditable evidence for each
   transition (old key retired, new key registered, actor, reason) on both the
   in-memory and SQLite registry.
2. Trust evidence recorded before rotation still verifies against the key active
   at its trust-evidence timestamp; records are never retroactively re-verified
   against the new key, and historical `TrustEvidence` is never recomputed from
   mutable catalog state (B1 contract).
3. Rotation outside the flow (bare re-registration, key swap mid-history) still
   fails with `PublisherKeyConflict`; no path broadens any frozen grant.
4. Reconcile the governing ADR: [ADR-104](../adr/ADR-104-extension-context-least-authority.md)
   owns the least-authority seam and no accepted ADR currently governs publisher
   key rotation. Either extend ADR-104 or land a short ADR with this slice, since
   the change alters a trust-root rule #952 pinned.
5. Tests + inventory note.

### 3. `public-catalog-support` (P2)

**Depends on:** slice 1 (reuses its durable-store posture; do not fork a second
persistence pattern).

**Scope.** Epic scope names "private organizational catalogs plus optional public
catalog support"; `lifecycle-proof.md` states "The catalog is per-org private;
there is no public publish/consume seam yet … the epic's public-catalog contract
is optional scope and stays open." Add the optional public/curated catalog seam as
a read-only distribution source alongside `CatalogService`'s private per-org
catalogs: same signed, snapshot-digested document format (`catalog_json`), one
curated public snapshot served to opted-in organizations, per-org opt-in as
explicit server-side policy state (not UI configuration truth — the org/workspace
policy engine and `PUT /policy/orgs/{org_id}` (`extensions.py:878`)
already model this shape), and discovery provenance that names the public snapshot
digest. Reuse `TrustPolicy.allowed_signer_keys` (`trust.py:18-31`) as the seam for
the curated signing key rather than inventing a second trust input. Verified gap
this slice also closes: catalog *publication* is process-lifetime
(`InMemoryCatalogStore` `catalog_service.py:52`, wired at `container.py:2630`,
pinned by `test_container_wiring.py:145`), so an org's published snapshot — and
therefore discovery — vanishes on restart while installed extensions keep
invoking (`catalog-integrity` stage). Persist published snapshots durably, with
the same digest/signature anchoring, so discovery survives restart without gaining
any install or activation authority (`CatalogService` holds none by contract).

**Acceptance criteria.**

1. An opted-in org discovers entries from the public catalog through the same
   digest/signature anchoring as private catalogs; a tampered public snapshot
   fails closed before any manifest reaches `inspect`.
2. An org without opt-in sees no public entries (structural, queryable policy
   state), and its install records cannot gain public-catalog provenance.
3. Public-catalog provenance (source + snapshot digest) is recorded on
   discovered/installed identities and is auditable.
4. A published catalog snapshot (private and public) survives restart; discovery
   after restart serves the identical digest-anchored entry set, and an org that
   never opted in still sees nothing.
5. Tests + inventory note.

### 4. `registry-admin-surface` (P3)

**Depends on:** slices 2-3 (administers what they introduce).

**Scope.** Publisher registration and catalog publish have no operator-facing
HTTP surface: `api/catalog.py` is read-only (three GET routes) and
`register_publisher` (`store.py:71`, `:236`, `sqlite_store.py:98`) /
`set_catalog` (`catalog_service.py:167`) are reachable only from core code and the
proof harness. Expose a governed registry administration API over the existing
core services: publisher registration (and slice 2's rotation endpoint), org
catalog publish/update, and public-catalog publication (slice 3), each behind the
same scope-authority check the lifecycle API uses
(`_require_scope_authority` `extensions.py:114`) plus `RequireAuth`, fail-closed,
delegating every rule to the core services — the API introduces no second
authorization path and no new authority.

**Acceptance criteria.**

1. Admin endpoints refuse callers without scope authority and cannot bypass core
   fail-closed checks (digest/signature/policy) by construction.
2. Publisher registration, catalog publish, and rotation through the API produce
   canonical auditable evidence indistinguishable in shape from core-driven
   transitions.
3. No endpoint mutates the public catalog except through the governed operator
   path from slice 3.
4. API tests + inventory note, and the route-contract gate
   (`scripts/check-api-route-contracts.py`) passes for every new route.

### 5. `lifecycle-reproof-closeout` (P2)

**Depends on:** slices 1-3 (4 optional but recommended).

**Scope.** Extend the executed proof and its documentation to cover the new seams,
then re-prove the whole epic. `scripts/extension_lifecycle_proof.py` proves
13 stages / 62 checks at this head, including `durable-restart` (line 1856 — the
*registry* layer only) and `canonical-truth-boundary` (line 1948). Add stages for
activation-pointer survival across restart (durable store), a publisher key
rotation, and public-catalog distribution with opt-in gating plus post-restart
discovery; update `lifecycle-proof.md`'s "Honest boundaries" so each previously
open boundary is either proven or still truthfully declared; keep the lineage
deterministic. Re-run the targeted extension suites and the CI gates the repo
requires for the touched packages.

**Acceptance criteria.**

1. The proof script proves the new stages end-to-end through production seams
   (no proof-side reimplementation) and its core lineage stays deterministic.
2. `lifecycle-proof.md` maps each epic #939 acceptance criterion to executed
   evidence and no longer lists a closed boundary as open (or truthfully declares
   any that remains).
3. `#939` can only then be closed with initiative #937 Gate B ("a signed extension
   can be discovered, inspected, authorized, installed, pinned,
   upgraded/rolled back where supported, disabled and removed with provenance")
   checked against the recorded run, not against prose.

## Deliberately not slices (verified boundaries, with owner)

- **No production activation loader is wired.** `container.py:2563` builds
  `ExtensionInstallService` over `UnwiredExtensionLoader` *on purpose*: "a
  deployment without an activation substrate can inspect and decide, but
  installation fails closed … Hosts that own activation replace
  `extension_install_service`". Dead-end issue #2649 was resolved this way
  (`8c0928c5f3`: typed `LoaderNotWiredError` instead of `NotImplementedError`,
  pinned by tests). Wiring a product-owned loader would be a new execution
  substrate, which belongs to M9-D/M9-E (#941/#942) — not a #939 slice.
- **Owned-resource purge policy beyond the seam.** The janitor seam, its
  fail-closed ordering, and the retain-by-default policy landed in B3; per-tenant
  purge policies are deployment configuration and #944's governance surface.
- **Out-of-tree multi-family reference repository.** Tracked as #980 by
  `lifecycle-proof.md`; that is M9-J (#948) territory.

## Constraints every slice inherits

- Canonical execution model (`Goal → Graph → Run → NodeRun → Attempt`) is
  referenced, never forked; extension status never writes canonical Goal/Run
  truth (the `canonical-truth-boundary` stage must keep passing).
- No new authorization path, grant authority, or dynamic-import bypass: authority
  flows only from the declared manifest through the frozen grant
  ([ADR-104](../adr/ADR-104-extension-context-least-authority.md);
  [ADR-068](../adr/ADR-068-unified-authorization-and-elevation.md) for the
  platform's single elevation model).
- Fail-closed is the default posture; any new seam (public catalog, rotation,
  admin API) trusts nobody until policy opts in.
- Contract-version questions follow
  [ADR-100526-9c55](../adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md);
  unsupported contract versions fail explicitly.
- Tests added per slice carry an inventory delta note under
  `docs/testing/inventory-notes/` (see the AGENTS.md distinction between suite
  inventory and the `quality/*.json` ledgers). Quality ledgers and ratchet
  authorizations are **not** edited in these implementation PRs; a floor raise
  takes two merges because grants are read from the merge base.
- Slices are dispatched independently; a partial PR cannot discharge the epic's
  acceptance contract.

## What changed at re-verification (vs the PR #2582 baseline)

Re-checked every claim against `47fe63e7`; the five slices and their priorities
stand. Corrections and additions:

1. **Slice 2 must cover both registry implementations.** The first plan cited
   only `store.py`; `SqliteExtensionInstallStore` shares the same
   `_ensure_same_key` gate (`sqlite_store.py:40`, `:107`), so a rotation flow in
   one store alone leaves the other refusing.
2. **Slice 2 gained an ADR criterion.** No accepted ADR governs publisher key
   rotation; ADR-104 covers the least-authority seam only.
3. **Slice 3 gained durable catalog publication.** Verified gap the first plan
   missed: `InMemoryCatalogStore` is the only `CatalogStore` implementation
   (`container.py:2630`), so discovery does not survive restart. Slice 3 now
   depends on slice 1 for the pattern.
4. **Slice 1 gained a loader criterion** so the durable-store work cannot quietly
   turn the deliberately unwired `UnwiredExtensionLoader` into an implicit
   activation path.
5. **Slice 4 gained the route-contract gate** and precise reachability refs for
   the currently unexposed core entry points.
6. **Executed evidence replaces assertion.** Proof (13/13 stages, 62/62 checks),
   the core extension battery (1351 passed, 5 skipped) and the extension/catalog
   API suites (54 passed) were re-run at this head, and an acceptance-criterion →
   behavior table was added in the sibling plans' shape.
