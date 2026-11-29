# EPIC M9-B slice plan — governed extension registry, discovery, signing, and install lifecycle (#939)

Planning artifact only. This file decomposes epic #939 into dispatchable
slices; it changes no product code and closes no issue. Baseline:
`develop@2b02406d839af165c1d1b3d98709db9093dd94a3`.

## Why the epic is open and what is already built

#939 was closed on 2026-10-23 and reopened on 2026-10-24 by the closeout-audit
correction (epic trackers close only when their child chain closes). Its three
original children are closed as fully solved and their machinery is in the
tree:

- **B1 (#952, closed)** — publisher identity, signatures, digests, immutable
  install records: `maistro.extensions.identity`, `verify` (real Ed25519,
  digest-then-signature, fail-closed), `store`/`sqlite_store` (durable
  registry twin), `types` (`PackageIdentity`, `ManifestSnapshot`,
  `TrustEvidence`).
- **B2 (#953, closed)** — inspect → authorize → install state machine with no
  pre-authorization code execution: `service.ExtensionInstallService`
  (inspect/authorize/install/pin/unpin/disable/resume/rollback/remove/
  expire_abandoned), `preflight`, `authority`, `effective_authority`,
  `policy`, fail-closed `UnwiredExtensionLoader`; HTTP surface in
  `maistro_server/api/extensions.py`.
- **B3 (#954, closed)** — post-install lifecycle with authority-delta
  reauthorization, proven by `scripts/extension_lifecycle_proof.py` (13/13
  stages) and `docs/extensions/lifecycle-proof.md`.
- Catalog protocol: `catalog_json` (signed, snapshot-digested documents) and
  `catalog_service` (per-org private catalogs, #979) with a read-only HTTP
  surface in `maistro_server/api/catalog.py`.

The reopen does not re-open B1–B3 work. What remains open are the boundaries
the lifecycle proof itself declares (`docs/extensions/lifecycle-proof.md`,
"Honest boundaries of this proof at its base commit"): the public-catalog
contract "stays open", activation-state restart durability is in-memory, and
the slices below close those plus the adjacent governance gaps. Do not
re-implement landed machinery; each slice extends the existing seams and must
preserve the canonical `Goal → Graph → Run → NodeRun → Attempt` model and the
single server-side authorization path.

## Slices (dependency order)

### Slice 1 — `durable-lifecycle-state-store` (P1)

**Depends on:** nothing.

**Scope.** The lifecycle state store (`ExtensionStore` protocol:
install records, states, active pointers, transitions —
`packages/maistro-core/src/maistro/extensions/store.py:337`) has only the
process-lifetime `InMemoryExtensionStore` (`store.py:406`, "Process-lifetime
implementation"); the server container wires exactly that
(`test_container_wiring.py`). The durable registry layer (B1 SQLite) outlives
activations, but #954's "lifecycle retries are idempotent and
crash/restart-safe" is only proven within one process, and
`lifecycle-proof.md` marks activation-pointer restart survival as an honest
boundary. Build the durable twin (SQLite, mirroring the
`SqliteExtensionInstallStore` posture): persist states, active pointers, and
the full transition trail behind the same `ExtensionStore` protocol — no new
store identity, no competing authority — and wire it in the server container
with the in-memory store kept as reference/test implementation. Remove and
disable must stay structural after restart (active pointer cleared ⇒ no new
use); a crash between authorization and activation must leave a truthful
recoverable intermediate state that a retry resolves without duplicating
records or broadening the frozen grant.

**Acceptance criteria.**

1. After a simulated process restart against the durable store, install
   states, the active pointer, and the transition trail are intact, and
   `disable`/`remove` still prevent new use structurally.
2. A lifecycle retry interrupted by restart completes idempotently: no
   duplicate install records, no authority beyond the frozen grant
   (`ArtifactMismatch` semantics unchanged).
3. The `ExtensionStore` protocol is unchanged; both implementations pass the
   same conformance tests; container wiring test updated; suite inventory
   note added under `docs/testing/inventory-notes/`.

### Slice 2 — `publisher-key-rotation` (P2)

**Depends on:** nothing (independent of Slice 1).

**Scope.** Re-registering a publisher under a different signing key is
refused fail-closed (`store.py` `_ensure_same_key`, `PublisherKeyConflict`
"rotation is a lifecycle flow, not a registry overwrite") — but the flow does
not exist. Implement governed key rotation as explicit, auditable lifecycle
transitions on the publisher record: retire the old key, register the new
key, with actor/reason/timestamp evidence persisted like install transitions.
Constraints: historical `TrustEvidence` stays durable and is never recomputed
from current key material (B1 contract); verification of an old record must
succeed against the key that was active at its trust-evidence timestamp;
rotation outside the flow (bare re-registration, key swap mid-history)
remains refused; rotation never changes any extension's granted authority.

**Acceptance criteria.**

1. The rotation flow completes and emits canonical auditable evidence for
   each transition (old key retired, new key registered, actor, reason).
2. Trust evidence recorded before rotation still verifies against the
   then-active key; records are not re-verified against the new key
   retroactively.
3. Re-registration under a different key outside the flow still fails with
   `PublisherKeyConflict`; no path broadens any frozen grant.
4. Tests + inventory note.

### Slice 3 — `public-catalog-support` (P2)

**Depends on:** nothing (independent of Slices 1–2); consumed later by the
M9-J distribution proof.

**Scope.** Epic scope names "private organizational catalogs plus optional
public catalog support"; `lifecycle-proof.md` states "the catalog is per-org
private; there is no public publish/consume seam yet. The epic's
public-catalog contract is optional scope and stays open." Add the optional
public/curated catalog seam as a read-only distribution source alongside
`CatalogService`'s private per-org catalogs: same signed, snapshot-digested
document format (`catalog_json`), one curated public snapshot served to
opted-in organizations, per-org opt-in as explicit server-side policy state
(not UI configuration truth), and discovery provenance that names the public
snapshot digest. Organizations that never opt in see nothing. No write path
lets an extension or tenant publish to the public catalog; publishing stays a
governed operator action.

**Acceptance criteria.**

1. An opted-in org discovers entries from the public catalog through the same
   digest/signature anchoring as private catalogs; a tampered public snapshot
   fails closed before any manifest reaches inspect.
2. An org without opt-in sees no public entries (structural, queryable
   policy state), and its install records cannot gain public-catalog
   provenance.
3. Public-catalog provenance (source + snapshot digest) is recorded on
   discovered/installed identities and is auditable.
4. Tests + inventory note.

### Slice 4 — `registry-admin-surface` (P3)

**Depends on:** Slices 2–3 (administers what they introduce).

**Scope.** Publisher registration and catalog publish currently have no
operator-facing HTTP surface: `api/catalog.py` is read-only (three GET
routes) and `register_publisher`/`set_catalog` are reachable only from core
code and the proof harness. Expose a governed registry administration API
over the existing core services: publisher registration (and Slice 2's
rotation endpoint), org catalog publish/update, and public-catalog
publication (Slice 3), each behind the same scope-authority check the
lifecycle API uses (`_require_scope_authority` + `RequireAuth`), fail-closed,
delegating every rule to the core services — the API introduces no second
authorization path and no new authority. Every admin mutation emits the same
auditable evidence as lifecycle transitions.

**Acceptance criteria.**

1. Admin endpoints refuse callers without scope authority and cannot bypass
   core fail-closed checks (digest/signature/policy) by construction.
2. Publisher registration, catalog publish, and rotation through the API
   produce canonical auditable evidence indistinguishable in shape from
   core-driven transitions.
3. No endpoint mutates the public catalog except through the governed
   operator path from Slice 3.
4. API tests + inventory note.

### Slice 5 — `lifecycle-reproof-closeout` (P2)

**Depends on:** Slices 1–3 (4 optional but recommended).

**Scope.** Extend the executed proof and its documentation to cover the new
seams, then re-prove the whole epic: add stages to
`scripts/extension_lifecycle_proof.py` for activation-pointer survival across
restart (durable store), a publisher key rotation, and public-catalog
distribution with opt-in gating; update `docs/extensions/lifecycle-proof.md`'s
"Honest boundaries" section so each previously open boundary is either proven
or still truthfully declared; keep the lineage deterministic. Re-run the
targeted extension suites and the CI gates the repo requires for the touched
packages.

**Acceptance criteria.**

1. The proof script proves the three new stages end-to-end through
   production seams (no proof-side reimplementation) and its core lineage
   stays deterministic.
2. `lifecycle-proof.md` maps each epic #939 acceptance criterion to executed
   evidence and no longer lists a closed boundary as open (or truthfully
   declares any that remains).
3. All epic acceptance bullets have reachable production behavior behind
   them: unsigned/tampered packages fail closed; no code execution before
   manifest/trust/compatibility checks; active version and publisher
   provenance queryable; authority increases require re-authorization;
   disable/remove stop new use while preserving historical evidence; every
   transition emits canonical auditable evidence.

## Constraints every slice inherits

- Canonical execution model (`Goal → Graph → Run → NodeRun → Attempt`) is
  referenced, never forked; extension status never writes canonical Goal/Run
  truth (the `canonical-truth-boundary` stage must keep passing).
- No new authorization path, grant authority, or dynamic import bypass:
  authority flows only from the declared manifest through the frozen grant.
- Fail-closed is the default posture; any new seam (public catalog, rotation,
  admin API) trusts nobody until policy opts in.
- Tests added per slice carry an inventory delta note under
  `docs/testing/inventory-notes/`; quality ledgers in `quality/*.json` are
  not edited in implementation PRs.
- Slices are dispatched independently; a partial PR cannot discharge the
  epic's acceptance contract.
