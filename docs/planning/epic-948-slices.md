# EPIC M9-J (#948) decomposition — slice plan

Epic: [#948](https://github.com/Agent-StrongHold/Project-mAIstro/issues/948) —
"Prove public/private catalog distribution and the full external extension
lifecycle" (milestone M9, priority P3, parent initiative #937).

This plan was produced at base `4cbbf425fa36` by reading the epic, its three
sub-issues (#979/#980/#981, **all closed as completed** via merged PRs #2020,
#2213, #2017/#2149 lineage), and the reachable code at that head. It does not
re-open sub-issue scope; it decomposes the **epic's own acceptance criteria**
— the cross-cutting proofs no single child owned — into sequenced slices the
backlog can carry.

## State at the decomposition base (evidence, not assumptions)

What is already landed and green at `4cbbf425fa36`:

- The lifecycle proof runs end to end: `uv run python
  scripts/extension_lifecycle_proof.py --out /tmp/...` → **`PROVED: 13/13
  stages, 62/62 checks`** (executed at the base commit), and
  `uv run pytest packages/maistro-core/tests/extensions/test_lifecycle_proof.py
  -x -q` → **22 passed**.
- Private org catalog (#979): `maistro.extensions.catalog_service` +
  `catalog_json` serve per-org snapshots with publisher metadata, search, and
  digest-anchored detail; per-org snapshot fidelity proven.
- Out-of-tree reference gallery (#980): `extensions/reference-gallery/` with
  four families (connector/tool, skill, capability-provider, renderer-plugin),
  deterministic publish/sign workflow, consumed through
  `tests/test_reference_gallery.py` and CI gates
  (`.github/workflows/ci.yml:166-168`).
- Full lifecycle (#981): discover → inspect → authorize → install → invoke →
  observe → update-fence → rollback/disable/remove → durable restart, with the
  canonical-execution stage running the tool family inside a real
  `Graph → Run → NodeRun → Attempt`.

What the tree itself declares still open (the honest-boundary text of
[`docs/extensions/lifecycle-proof.md`](../extensions/lifecycle-proof.md) and
the code):

1. **The proof still consumes proof-side stand-ins, not the landed gallery**
   — `scripts/extension_lifecycle_proof.py::stage_build_catalog` builds
   scratch artifacts; the doc still says the out-of-tree repository "remains
   **#980**" (`docs/extensions/lifecycle-proof.md:71`), which is stale since
   PR #2213 landed `extensions/reference-gallery/`.
2. **Provider/UI-family canonical execution is not claimed** — the
   `canonical-execution` stage drives only the tool-family governed
   Invocation seam; the doc explicitly leaves provider/Agent-Graph/domain-UI
   routing "with the remaining M9-D/M9-E lanes" (lines 94–95, 105).
3. **No public catalog/discovery seam** — `CatalogService` is per-org private
   (`set_catalog` is the only write path); the proof's `distribution` stage
   states "no cross-org distribution seam exists yet", and the doc says the
   epic's public-catalog contract "is optional scope and stays open".
4. **Activation-state restart durability is in-memory by design** — the B2
   activation store is process-lifetime; restart durability is proven only at
   the durable registry layer.
5. **Clean-install reproducibility/documentation** has no operator-facing
   runbook that executes a fresh install consuming the reference catalog with
   no extension source in-tree.

## Slices (dependency order)

### Slice 1 — `gallery-driven-lifecycle-proof` (P1)

Drive the lifecycle proof's catalog/artifact stages through the **landed
reference-gallery snapshot** (`extensions/reference-gallery/tools/publish.py`
→ `catalog.json` + wheels) instead of proof-side stand-in bytes.

Scope:

- Replace the proof's scratch catalog build with consumption of the
  gallery's published snapshot via the production import surface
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
- the stale "remains #980" boundary text can be truthfully updated (full doc
  reconciliation is Slice 5).

Depends on: nothing (all prerequisites landed).

### Slice 2 — `provider-ui-canonical-execution` (P1)

Extend the proof's `canonical-execution` stage so the **provider and
UI/renderer families execute through canonical seams**, not merely
register/activate.

Scope:

- provider family: a registered external adapter model (`register_adapter_models`)
  is selected and invoked inside a canonical `Graph → Run → NodeRun → Attempt`,
  with the `Capability → Provider → Binding → Invocation` row carrying
  Run → NodeRun → Attempt correlation and extension provenance
  (attribution per `capabilities/providers/extension_attribution.py`);
- UI/renderer family: the installed pack projects canonical state through the
  governed UI extension seam (`maistro.extensions.ui`), observable from
  canonical state without write access to Goal/Run truth;
- preserve the `canonical-truth-boundary` stage: no module under
  `maistro/extensions` imports `maistro.runs`, `maistro.goals`, or
  `maistro.graph` beyond the declarative pack-contract types;
- one artifact digest links catalog entry → install record → executed code
  for each family that executes.

Acceptance criteria:

- the `canonical-execution` stage (or its documented successor) proves at
  least tool, provider, and UI families executing/observing through
  canonical seams inside a real Attempt, each with full provenance;
- the epic criterion "provider, connector/tool, Agent/Graph or domain/UI
  extension families installed and invoked through canonical seams" is
  claimed in the proof without an attached "not claimed" caveat;
- the truth-boundary structural check still passes with the new stages.

Depends on: Slice 1 (the proof drives gallery artifacts by then).

### Slice 3 — `public-catalog-contract` (P2)

The epic's **optional public catalog/discovery contract**: a read-only public
discovery seam beside the per-org private catalogs.

Scope:

- a public listing/discovery read surface (store + service) that any fresh
  instance can consume without an org-seeded snapshot, while `set_catalog`
  private snapshots keep their per-org isolation semantics;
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
- the outage/tamper pins still hold: discovery fails loudly while installed
  pinned extensions keep invoking and the audit trail stays queryable;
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
  lock), record it in an ADR and make the `durable-restart` stage note and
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
  unexplained "in-memory by design" caveat without either the durable
  pointer or the ADR-backed scoping;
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
  (`docs/extensions/lifecycle-proof.md:71` "remains #980", and any
  "stays open" lines superseded by Slice 3's landing decision);
- regenerate `lineage.json`/`lineage.md` and map **every** #948 acceptance
  criterion to the executed stage/check that proves it, per family, with the
  canonical object/evidence links (catalog entry digest → lock → install
  record → grant → Attempt/Invocation ids → event provenance);
- state any remaining limits truthfully (e.g., Agent/Graph-family routing if
  it remains with M9-D);
- keep the doc's CI claim true: the Formal Conformance workflow still runs
  the script on every candidate.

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
