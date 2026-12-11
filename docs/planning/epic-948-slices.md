# EPIC M9-J (#948) decomposition — slice plan (revision 2)

Epic: [#948](https://github.com/Agent-StrongHold/Project-mAIstro/issues/948) —
"Prove public/private catalog distribution and the full external extension
lifecycle" (milestone M9, priority P3, parent initiative
[#937](https://github.com/Agent-StrongHold/Project-mAIstro/issues/937)).

Planning artifact only. This file decomposes the epic into dispatchable
slices; it changes no product code and closes no issue. Machine-readable
form: [`epic-948-slices.json`](epic-948-slices.json).

Baseline: `develop@47fe63e702418cf271e00f80511f27ace619173c`. This supersedes
the baseline of the first decomposition (PR #2575, merged as `4d549283c6`,
written at `develop@4cbbf425fa`). Every claim below was re-checked against
this head instead of trusted, and executed evidence was collected in place
(the ["Re-verification at 47fe63e702"](#re-verification-at-47fe63e702) section
at the end lists what changed and what was re-executed).

The epic's three sub-issues (#979/#980/#981) are closed as completed via
merged PRs (#2149 lineage: private catalog, reference gallery, full lifecycle
proof). This plan does not re-open their scope; it decomposes the **epic's own
acceptance criteria** — the cross-cutting proofs no single child owned — into
sequenced slices the backlog can carry. It was re-verified against the
reachable code at this head, not against the sub-issues' claims.

## State at 47fe63e702 (executed evidence, not assumptions)

What is landed and was re-executed at this head:

- The lifecycle proof runs end to end: `uv run python
  scripts/extension_lifecycle_proof.py --out /tmp/...` → **`PROVED: 13/13
  stages, 62/62 checks`** (executed at this head), and
  `uv run pytest packages/maistro-core/tests/extensions -q` → **1351 passed,
  5 skipped**.
- Private org catalog (#979): `maistro.extensions.catalog_service`
  (`CatalogStore` protocol `catalog_service.py:31`, `InMemoryCatalogStore`
  `catalog_service.py:52`, `CatalogService` `catalog_service.py:151`;
  `set_catalog` `catalog_service.py:167` is the only write path) +
  `catalog_json` serve per-org snapshots with publisher metadata, search, and
  digest-anchored detail; catalog suites → **44 passed**
  (`packages/maistro-server/tests/api/test_catalog_api.py`,
  `packages/maistro-core/tests/extensions/test_catalog_service.py`,
  `packages/maistro-core/tests/extensions/test_catalog_json.py`).
- Out-of-tree reference gallery (#980): `extensions/reference-gallery/` with
  four families (connector/tool, skill, capability-provider, renderer-plugin),
  deterministic publish/sign workflow, consumed through
  `tests/test_reference_gallery.py` → **20 passed**, and CI gates
  (`.github/workflows/ci.yml:166-168`).
- Full lifecycle (#981): discover → inspect → authorize → install → invoke →
  observe → update-fence → rollback/disable/remove → durable restart, with the
  canonical-execution stage running the tool family inside a real
  `Graph → Run → NodeRun → Attempt`
  (`scripts/extension_lifecycle_proof.py:1368`). The proof still runs on
  every candidate (`.github/workflows/formal-conformance.yml:160`).
- **Landed since the first decomposition** (three extension-adjacent changes,
  all accounted for in the slices below):
  - `d621e0ab1f` (PR #2593, M9-I1/#976): extension attribution now rides the
    tool/Skill execution seam — `tool_skill/registration.py:290` stamps
    `config["extension_attribution"]` (fail-closed validation at
    `registration.py:271-290`), `tool_skill/execution.py:608` reads it from
    the resolved binding, and terminal audit events carry
    `provenance["extension"]` beside — never inside — the canonical
    correlation namespace (`tool_skill/execution.py:20`). Attribution suite →
    **16 passed** (`test_tool_skill_attribution.py`).
  - `767fc83b66` (PR #2607): M9 milestone validation round; rich-wrap flake
    repairs and tool_skill conformance hardening; no semantic slice change.
  - `8c0928c5f3` (PR #2656, #2649): `UnwiredExtensionLoader.load` now raises
    the typed `LoaderNotWiredError` (exported from
    `maistro/extensions/__init__.py`) instead of a bare
    `NotImplementedError`; fail-closed behavior pinned by tests. No semantic
    slice change (the loader boundary itself was already the contract).

What the tree itself declares still open (the honest-boundary text of
[`docs/extensions/lifecycle-proof.md`](../extensions/lifecycle-proof.md) and
the code, line numbers re-pinned at this head):

1. **The proof still consumes proof-side stand-ins, not the landed gallery**
   — `scripts/extension_lifecycle_proof.py::stage_build_catalog`
   (`extension_lifecycle_proof.py:912`) builds scratch artifacts; the doc
   still says the out-of-tree repository "remains **#980**"
   (`docs/extensions/lifecycle-proof.md:71`), which is stale since PR #2213
   landed `extensions/reference-gallery/`.
2. **Provider/UI-family canonical execution is not claimed** — the
   `canonical-execution` stage (`extension_lifecycle_proof.py:1368`) drives
   only the tool-family governed Invocation seam; the doc explicitly leaves
   provider/Agent-Graph/domain-UI routing "with the remaining M9-D/M9-E
   lanes" (`docs/extensions/lifecycle-proof.md:95`, acceptance row
   `:105` — "(stated above, not claimed)").
3. **No public catalog/discovery seam** — `CatalogService` is per-org private
   (`set_catalog` `catalog_service.py:167` is the only write path); the
   `public_distribution` stage (`extension_lifecycle_proof.py:941`) serves
   the *private* per-org snapshot, and the doc says the epic's
   public-catalog contract "is optional scope and stays open"
   (`docs/extensions/lifecycle-proof.md:81-82`).
4. **Activation-state restart durability is in-memory by design** — the B2
   activation store documents itself as "process lifetime, explicitly not a
   restart-surviving store" (`maistro/extensions/store.py:18`); the proof's
   `durable-restart` stage (`extension_lifecycle_proof.py:1854`) records the
   caveat in its lineage note (`:1936`, `:1942`), and the doc repeats it
   (`docs/extensions/lifecycle-proof.md:63-64`, `:83-84`). Restart durability
   is proven only at the durable registry layer.
5. **Clean-install reproducibility/documentation** has no operator-facing
   runbook that executes a fresh install consuming the reference catalog with
   no extension source in-tree (`docs/extensions/` has guides, not an
   executed fresh-install procedure).

## Slices (dependency order)

### Slice 1 — `gallery-driven-lifecycle-proof` (P1)

Drive the lifecycle proof's catalog/artifact stages through the **landed
reference-gallery snapshot** (`extensions/reference-gallery/tools/publish.py`
→ `catalog.json` + wheels) instead of proof-side stand-in bytes.

Scope:

- Replace the proof's scratch catalog build
  (`extension_lifecycle_proof.py:912`) with consumption of the gallery's
  published snapshot via the production import surface
  (`maistro.extensions.catalog_json.parse_catalog_json`);
- exercise inspect → authorize → install for **all four gallery families**
  through `ExtensionInstallService`, each loaded only from installed
  artifact bytes;
- keep the determinism contract: gallery publish is byte-deterministic, so
  the lineage core digest stays reproducible across runs;
- keep the negative pins intact (tampered artifact refused before code runs;
  lying identity recorded `FAILED` with nothing active).

Acceptance criteria:

- the proof script runs green against the gallery snapshot with no
  proof-side stand-in catalog path left in `stage_build_catalog`;
- every gallery family is installed through the governed path (no editable
  or source-tree import) and each install record's artifact digest equals
  the gallery-published package digest;
- `TestProofDeterminism` still pins byte-identical cores across two runs;
- the stale "remains #980" boundary text
  (`docs/extensions/lifecycle-proof.md:71`) can be truthfully updated (full
  doc reconciliation is Slice 5).

Depends on: nothing (all prerequisites landed). Environment note for
implementers: a fresh worktree venv must run `uv sync --locked --extra dev`
before touching this slice — the base-only venv (what a bare `uv run`
creates) lacks the editable `reference-greeter`/gallery packages
(`pyproject.toml:100`, `pyproject.toml:591`) and
`test_tool_skill_conformance.py::test_reference_extension_registers_and_runs_out_of_tree`
then fails with `ModuleNotFoundError: No module named 'reference_greeter'`,
masquerading as a regression. Re-executed at this head: after the dev sync,
the same test passes (suite → 1351 passed, 5 skipped).

### Slice 2 — `provider-ui-canonical-execution` (P1)

Extend the proof's `canonical-execution` stage so the **provider and
UI/renderer families execute through canonical seams**, not merely
register/activate.

Scope:

- provider family: a registered external adapter model
  (`register_adapter_models`) is selected and invoked inside a canonical
  `Graph → Run → NodeRun → Attempt`, with the
  `Capability → Provider → Binding → Invocation` row carrying
  Run → NodeRun → Attempt correlation and extension provenance
  (attribution per
  `packages/maistro-core/src/maistro/capabilities/providers/extension_attribution.py`);
- UI/renderer family: the installed pack projects canonical state through the
  governed UI extension seam (`maistro.extensions.ui`), observable from
  canonical state without write access to Goal/Run truth;
- **build on the attribution seam landed since revision 1**: the M9-I1
  carrier pattern (declare in registration, stamp `config["extension_attribution"]`
  at `tool_skill/registration.py:290`, read at
  `tool_skill/execution.py:608`, emit `provenance["extension"]` beside the
  canonical correlation namespace at `tool_skill/execution.py:20`) is the
  template the provider and UI families must follow so every family's
  executed artifact carries the same provenance shape;
- preserve the `canonical-truth-boundary` stage
  (`extension_lifecycle_proof.py:1946`): no module under `maistro/extensions`
  imports `maistro.runs`, `maistro.goals`, or `maistro.graph` beyond the
  declarative pack-contract types;
- one artifact digest links catalog entry → install record → executed code
  for each family that executes.

Acceptance criteria:

- the `canonical-execution` stage (or its documented successor) proves at
  least tool, provider, and UI families executing/observing through
  canonical seams inside a real Attempt, each with full provenance;
- the epic criterion "provider, connector/tool, Agent/Graph or domain/UI
  extension families installed and invoked through canonical seams" is
  claimed in the proof without an attached "not claimed" caveat
  (`docs/extensions/lifecycle-proof.md:105` row rewritten);
- the truth-boundary structural check still passes with the new stages.

Depends on: Slice 1 (the proof drives gallery artifacts by then).

### Slice 3 — `public-catalog-contract` (P2)

The epic's **optional public catalog/discovery contract**: a read-only public
discovery seam beside the per-org private catalogs.

Scope:

- a public listing/discovery read surface (store + service) that any fresh
  instance can consume without an org-seeded snapshot, while `set_catalog`
  (`catalog_service.py:167`) private snapshots keep their per-org isolation
  semantics;
- publisher onboarding/signing-identity metadata on public entries
  (publisher id, key reference, certification status) sufficient for the
  operator inspection already demanded by #979's acceptance;
- compatibility and requested-permission metadata in public search/filter;
- preserve the two structural invariants: the catalog (public or private)
  **cannot grant runtime authority** — the governed install lifecycle stays
  the only path to running code — and catalog outage cannot disable
  installed pinned extensions (regression-pin both);
- offline/cache behavior for public metadata mirroring the private snapshot
  digest model.

Acceptance criteria:

- a fresh instance with no org seeding discovers candidate extensions from
  the public seam, with digest-anchored identities identical to what a
  private seeded org would serve;
- private per-org catalogs remain isolated: an unseeded org still sees
  nothing through the private path, and public visibility is an explicit
  publisher act, not ambient;
- the outage/tamper pins still hold
  (`extension_lifecycle_proof.py:1563`): discovery fails loudly while
  installed pinned extensions keep invoking and the audit trail stays
  queryable;
- install authority is still derived exclusively from the governed
  lifecycle (no write path from catalog to activation).

Depends on: nothing; independent of Slices 1–2 (can run in parallel), but
Slice 5 consumes it.

### Slice 4 — `activation-restart-durability` (P2)

Close the activation-durability boundary: make activation state survive
process restart **or** scope the boundary explicitly with an ADR and upgrade
the proof to say exactly what is and is not durable.

Scope:

- durable activation pointers (active version, disabled/rollback state) in a
  supported store consistent with the B1 registry + SQLite install store, so
  the #981 scenario step 12 ("restart and verify durable lifecycle state
  throughout") is fully true end to end;
- restart semantics for disable → resume and rollback across a restart;
- if a deliberate design boundary is chosen instead (activation stays
  process-lifetime and every start re-derives from the durable registry +
  lock), record it in an ADR and make the `durable-restart` stage
  (`extension_lifecycle_proof.py:1854`; caveat note `:1936`/`:1942`) and
  doc state that truthfully, with a proof check that a restart re-derives
  the identical active set from the durable layer;
- no competing execution authority: activation remains downstream of the
  governed install lifecycle and never writes canonical Goal/Run truth.

Acceptance criteria:

- after a process restart, an operator observing lifecycle state sees
  exactly the pre-restart truth (active pointer, disabled, rolled-back), or
  the ADR documents the chosen boundary and the proof pins re-derivation
  from the durable registry;
- the `durable-restart` stage's lineage note no longer carries an
  unexplained "in-memory by design" caveat (`:1936`) without either the
  durable pointer or the ADR-backed scoping;
- #981 acceptance "upgrade/remove/restart behavior matches durable registry
  state" remains green with the new behavior.

Depends on: nothing; independent of Slices 1–3.

### Slice 5 — `lifecycle-proof-closeout` (P2)

**Epic closeout evidence**: reconcile the proof document and regenerated
lineage with the post-Slice-1..4 reality, so the epic's final criterion —
"one public proof documents every canonical object/evidence link from
catalog entry through executed Run/Invocation" — is accurate.

Scope:

- remove/rewrite the stale honest-boundary text
  (`docs/extensions/lifecycle-proof.md:71` "remains #980", `:83-84`
  activation caveat, and the "stays open" lines superseded by Slice 3's
  landing decision);
- regenerate `lineage.json`/`lineage.md` and map **every** #948 acceptance
  criterion to the executed stage/check that proves it, per family, with the
  canonical object/evidence links (catalog entry digest → lock → install
  record → grant → Attempt/Invocation ids → event provenance);
- state any remaining limits truthfully (e.g., Agent/Graph-family routing if
  it remains with M9-D);
- keep the doc's CI claim true: the Formal Conformance workflow still runs
  the script on every candidate (`.github/workflows/formal-conformance.yml:160`).

Acceptance criteria:

- zero stale claims: every sentence in the honest-boundaries section matches
  reachable behavior at the slice's head;
- each epic acceptance row cites an executed proof check (not a plan);
- `uv run python scripts/extension_lifecycle_proof.py` exits green and the
  committed doc's "PROVED n/n stages, n/n checks" line matches the actual
  output;
- doc-links and backlog consistency gates pass.

Depends on: Slices 1–4 (it reconciles their outcomes into one document).

### Slice 6 — `clean-install-repro-docs` (P3)

Fresh-install reproducibility and operator/external-developer documentation.

Scope:

- an operator runbook that executes a genuinely clean install — no extension
  source in-tree — consuming the reference catalog through publish →
  discover → inspect → authorize → install → invoke, with every command and
  expected evidence link;
- external-developer documentation for the gallery as the copy-from
  template: publisher onboarding, signing-identity handling (private keys
  out of the repository), versioning/deprecation, SDK validation;
- offline/cache behavior and catalog-outage expectations written for
  operators, matching the proven invariants.

Acceptance criteria:

- the runbook's commands, executed on a clean checkout, reproduce the
  documented evidence end to end;
- documentation links resolve (doc-links gate) and describe only reachable
  behavior;
- the epic scope item "clean-install reproducibility and documentation" is
  discharged with an executed, not asserted, procedure.

Depends on: Slice 5 (documents the reconciled final state).

## Dependency graph

```
S1 gallery-driven-lifecycle-proof ─┐
S2 provider-ui-canonical-execution ┤
S3 public-catalog-contract ────────┼─→ S5 lifecycle-proof-closeout ─→ S6 clean-install-repro-docs
S4 activation-restart-durability ──┘
```

S1–S4 are mutually independent and may proceed in parallel; S5 and S6 are
sequential closeout. S2 depends on S1 only through the shared proof harness.

## Epic-acceptance map (#948 → behavior at this head)

| EPIC M9-J criterion | Status at 47fe63e702 | Where it is proven / which slice closes it |
|---|---|---|
| a fresh install with no extension source in-tree consumes the reference catalog | partially | every proof stage consumes only catalog → lock → governed install → artifact bytes (`code-runs-only-from-artifact`); the gallery is consumed out-of-tree by `tests/test_reference_gallery.py` (20 passed) — **Slice 6** executes the full fresh-install runbook |
| operator can inspect permissions/trust/version/dependencies before install | proven | `inspect` (`extension_lifecycle_proof.py:1072`) + `public_distribution` (`:941`): manifest-only evaluation, per-version detail with declared permissions and pinned digests |
| provider, connector/tool, Agent/Graph or domain/UI families installed and invoked through canonical seams | partially | connector/tool: `canonical-execution` (`:1368`) inside a real Attempt; provider/UI routing "not claimed" (`docs/extensions/lifecycle-proof.md:105`) — **Slice 2** claims them; Agent/Graph routing stays with M9-D/M9-E (see "deliberately not slices") |
| update requiring broader authority triggers explicit re-authorization | proven | `update_and_fence` (`extension_lifecycle_proof.py:1221`): install-before-decision fenced, denial terminal, grants never transfer across versions |
| rollback/disable/remove truthful, historical evidence preserved | proven | `disable_rollback_remove` (`extension_lifecycle_proof.py:1628`): remove is terminal for authority, idempotent, evidence-preserving |
| catalog outage does not break already-installed pinned extensions | proven | `catalog_tamper_and_outage` (`extension_lifecycle_proof.py:1563`): discovery fails loudly; installed extension keeps invoking; audit trail queryable |
| one public proof documents every canonical object/evidence link from catalog entry through executed Run/Invocation | partially | `lineage.json`/`lineage.md` covers the tool family end to end; stale honest-boundary text remains — **Slices 1–5** extend it to the gallery-driven, multi-family reality |

## Deliberately not slices

These adjacent items are owned elsewhere; no slice above duplicates them:

- **Agent/Graph-family canonical routing** — owned by the M9-D/M9-E epics
  (#942 plan, revision 2 at this head). Slice 2 claims only provider and
  UI/renderer families and states the boundary truthfully.
- **Registry, publisher-key rotation, durable lifecycle state store** —
  owned by the M9-B epic (#939 plan, re-baselined at this head). Slice 4
  consumes that machinery; it does not re-implement it.
- **Extension attribution carrier design** — owned by M9-I (#946 plan);
  landed for the tool family by `d621e0ab1f`. Slice 2 *consumes* the pattern.
- **Host-loader wiring boundary** (#2649, dead-end inventory #2628) — the
  typed `LoaderNotWiredError` fix landed (`8c0928c5f3`); hosts that wire a
  loader are outside the epic's proof scope.
- **#980 reference repository itself** — closed as completed; the gallery is
  landed and gated (`ci.yml:166-168`). Slice 1 only re-routes the proof's
  consumption of it.

## Re-verification at 47fe63e702

Revision 1 (PR #2575, merged as `4d549283c6` at `develop@4cbbf425fa`) named
the same six slices; the JSON is deliberately untouched (same slugs and
priorities, so backlog seeding is unchanged). What this revision changed and
re-executed:

- **Baseline refreshed and all five open-boundary claims re-verified in
  code** at this head — none has landed since; line refs re-pinned
  (e.g., the stale "remains #980" text moved to
  `docs/extensions/lifecycle-proof.md:71`; `stage_build_catalog` sits at
  `extension_lifecycle_proof.py:912`).
- **Executed evidence collected at this head**: proof → `PROVED: 13/13
  stages, 62/62 checks`; extensions suite → 1351 passed, 5 skipped;
  attribution suite → 16 passed; catalog suites → 44 passed; gallery suite →
  20 passed.
- **Slice 2 scope updated** for the attribution seam landed by `d621e0ab1f`
  (PR #2593): the M9-I1 carrier pattern is now the template for provider/UI
  provenance instead of a to-be-designed shape.
- **Environment trap recorded** in Slice 1: a fresh worktree venv fails
  `test_reference_extension_registers_and_runs_out_of_tree` with
  `ModuleNotFoundError: No module named 'reference_greeter'` until
  `uv sync --locked --extra dev` installs the editable reference packages —
  re-executed locally: failure observed base-only, pass observed after dev
  sync (1351 passed, 5 skipped).
- **"Deliberately not slices" added** so no slice duplicates the M9-B/M9-D/
  M9-E/M9-I plans or the #2649 host-loader boundary.
- **Epic-acceptance map added**: each #948 criterion now states its status
  (proven / partially) and the stage or slice that owns it.
- Changes since revision 1 that were checked and found **not** to alter the
  plan: `767fc83b66` (milestone validation flake repairs) and `8c0928c5f3`
  (typed `LoaderNotWiredError` — a failure-type change, not a durability or
  authority change).
- **Re-verified after the develop sync to `358e845776`** (only sibling
  planning docs changed since `47fe63e702` — zero product-code diff): all
  line refs re-checked in place, two citation imprecisions corrected
  (public-catalog quote re-pinned to `lifecycle-proof.md:81-82`; catalog
  suite paths corrected to their real locations under
  `packages/maistro-core/tests/extensions/`), and the executed evidence
  re-run at the synced head: proof → `PROVED: 13/13 stages, 62/62 checks`;
  extensions suite → 1351 passed, 5 skipped; attribution → 16 passed;
  catalog suites → 44 passed; gallery suite → 20 passed.
