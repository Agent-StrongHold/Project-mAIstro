# Epic #938 slice plan — [EPIC M9-A] public extension SDK, manifest, and canonical extension contract

Decomposition of [epic #938](https://github.com/Agent-StrongHold/Project-mAIstro/issues/938)
(initiative [#937](https://github.com/Agent-StrongHold/Project-mAIstro/issues/937),
milestone M9) into supervised slices. Machine-readable form:
[`epic-938-slices.json`](epic-938-slices.json).

## Frozen scope and architecture

This is a **planning-only handoff**, not implementation or epic acceptance.
The supplied dispatch snapshot (2026-12-11) covers #938, parent #937, and
children #949/#950/#951. No GitHub re-fetch or mutation is needed. Both plan
files already exist at this round's starting HEAD `38cb725893`; this revision
preserves that decomposition and revalidates it after completing the preserved
develop sync to the frozen base `358e845776`.

Preserve `Goal → Graph → Run → NodeRun → Attempt` and the canonical
`Capability → Provider → Binding → Invocation` authorization path. No slice
creates a scheduler, Goal store, Event authority, or authorization bypass.
[ADR-104](../adr/ADR-104-extension-context-least-authority.md) governs the
production context/lifecycle in `maistro.extensions`; the standalone harness
is a fixture-based conformance tool, **not** production execution proof.
[ADR-100526-9c55](../adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md)
keeps host compatibility decisions metadata-only and contract versions
independent of lockstep package releases. Its deliberate host-parser
duplication does not authorize a competing manifest schema: the harness
itself names `maistro-ext-sdk` as normative.

## State of the epic at decomposition time

The frozen snapshot reports all three children **closed**. The following
artifacts exist locally; closed issues alone do not prove their acceptance:

| Child | Landed as |
|---|---|
| #949 (M9-A1, SDK + manifest schema) | `packages/maistro-ext-sdk` — `contract.py` (literal `EXTENSION_CONTRACT_VERSION = "1.0.0"` independent of the lockstep package version), `manifest.py` + `validation.py` (strict manifest validation that never imports extension code; import-bomb tripwire tests in `tests/test_out_of_tree_validation.py`), `cli.py` (`maistro-ext-sdk validate|schema|new`) |
| #950 (M9-A2, context + lifecycle, least authority) | `packages/maistro-core/src/maistro/extensions/{context,lifecycle,host}.py` — production context, declared/granted services and effects, canonical Invocation routing and cancellation; `test_extension_contract_conformance.py` and `test_extension_reference_execution.py`. Separately, `maistro-ext-harness` projects fixture data through `grants.py` and `context.py`; that is local conformance evidence only. |
| #951 (M9-A3, public-only imports + reference docs) | `scripts/check-extension-imports.py` (static gate), `scripts/check-reference-extension.py` (physical gate: wheel build + fresh venv + staged tests), `scripts/check-extension-scaffold.py` (scaffold → build → conform → certify → sign → verify, 5 family templates), `docs/extensions/*` (authoring guide, manifest reference, lifecycle + capability examples) |

Host-side contract versioning / feature negotiation / deprecation policy lives
in `packages/maistro-core/src/maistro/extensions/compat.py` per
[ADR-100526-9c55](../adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md).

### Fresh local evidence after develop sync

These checks were rerun at source HEAD `6f8c63d49f`, not inherited from previous
attempt claims. Subsequent edits in this round are documentation/process
metadata only. Logs are `local-*.log` in job directory
`/home/dev/maistro/jobs/a5837ab52df240c190ae224776702250`:

- `uv run pytest packages/maistro-ext-sdk/tests packages/maistro-ext-harness/tests -x -q` → **420 passed**.
- `uv run pytest packages/maistro-core/tests/extensions/test_extension_contract_conformance.py packages/maistro-core/tests/extensions/test_extension_reference_execution.py packages/maistro-core/tests/extensions/test_compat.py -x -q` → **97 passed**. This exercises the production host through canonical Attempt execution and governed Invocation services using in-memory stores; it is not deployed-service proof.
- `uv run python scripts/check-extension-imports.py` → `ok: 1 extension package(s) import only the public SDK`.
- `uv run python scripts/check-reference-extension.py` → `ok: reference-greeter builds and tests in a clean environment`.
- `uv run python scripts/check-extension-scaffold.py` → all **5** family templates and the reference extension pass; negative control refused.
- `uv run ruff check .` and `uv run ruff format --check .` → pass (**7930** files already formatted).
- Source-only manifest probes reproduce both G5 disagreements below, confirm
  all three contract literals are `1.0.0`, and confirm both validators reject
  the unknown capability `host.kernel` (`local-manifest-probes.log`).
- `uv run python scripts/check-doc-links.py` → **0 broken relative links**;
  `uv run python scripts/check-backlog-consistency.py` → **167 items OK**.

No driver `check-*.log` files exist in the supplied job directory; driver
claims are therefore UNVERIFIED. `.github/workflows/release.yml` statically
includes the SDK in `PUBLISH_SET` and runs `verify-wheel-imports.py`; no
release/publishing workflow was executed here.

### Epic acceptance criteria → current coverage

1. *one minimal external package can be built outside the MAIstro repo* → `check-extension-scaffold.py` + `check-reference-extension.py` (CI-gated in `ci.yml`).
2. *manifest is machine-validatable before loading code* → `maistro_ext_sdk.validate_extension_dir` + import-bomb tripwires.
3. *public API surface separately versioned from internal modules* → `contract.py` literal + `test_import_hygiene.py`; policy per ADR-100526-9c55.
4. *extension code cannot receive undeclared authority merely by importing SDK objects* → production `ExtensionHost` narrows configuration/service grants; context refuses undeclared/ungranted effects; the 97-test production run covers these seams. Harness grant tests are supplementary, not the authority.
5. *conformance tests fail on private-internal dependency or undeclared capability use* → SDK/harness suites exercise `security.py` / certification rejection, and the scaffold gate's negative control fails as intended. Production conformance/reference suites separately check refused effects and scope mismatch.
6. *SDK examples work from a clean published/installable environment* → clean-venv gates prove **checkout-built installable** wheels. Validation against the exact release SDK wheel and published index bytes remains **UNVERIFIED** (slice 4); those are not equivalent claims.

### Residual gaps this plan closes

- **G1 — contract-version drift.** The extension contract version exists as
  three independent literals; the inspected SDK version tests and harness
  reference anchor do not cross-check all three:
  `maistro_ext_sdk.contract.EXTENSION_CONTRACT_VERSION`,
  `maistro.extensions.compat.CONTRACT_VERSION`, and
  `maistro_ext_harness.contract.CONTRACT_VERSION` (all `"1.0.0"` today). One
  bumped without the others silently splits the contract.
- **G2 — release-artifact example proof.** Existing gates build their own
  wheels; the release workflow only import-checks its SDK wheel. The SDK
  `pyproject.toml` packages `src/maistro_ext_sdk`, **not** the example directory.
  A release smoke must stage the version-matched example separately, not
  assume it is installed inside the wheel.
- **G3 — SDK surface change review.** The inspected SDK version/import tests
  check independence and hygiene, not an exact export/schema snapshot.
  Production context already has surface conformance under ADR-104; do not
  duplicate or replace that test with an SDK export lock.
- **G4 — incomplete epic-level evidence.** An SDK/harness aggregate alone
  cannot establish production authority/cancellation behavior or release-byte
  correctness. The table above starts that separation, but closure needs a
  final-head record with no unresolved criteria, including G2 and G5.
- **G5 — manifest preflight divergence (reproduced).** Copy
  `packages/maistro-ext-sdk/examples/minimal-extension/extension.json` and
  change only `contract` to `>=1.1.0,<2.0.0`. SDK `manifest_from_dict` rejects
  it with `does not include the contract version this SDK publishes (1.0.0)`;
  harness `load_manifest_bytes` accepts it. Changing only `version` to
  `1.0.0-rc.1` yields SDK acceptance but harness `must be MAJOR.MINOR.PATCH`.
  These probes require only the two packages' source paths on `PYTHONPATH`;
  they are not clean-install proof. `Draft202012Validator(public_json_schema())`
  also accepts the future-floor manifest: schema validation does not replace
  semantic compatibility preflight. Document that distinction rather than
  demanding that JSON Schema implement host policy.

## Slices (dependency order)

Stable existing slugs are retained for supervisor deduplication; G5 adds one
new slice. All future test additions require an `inventory-delta:` note in
`docs/testing/inventory-notes/`; this planning revision adds no tests and
changes no inventory baselines, grants, or debt ledgers.

### 1. `epic-938-acceptance-evidence` — Epic 938 acceptance evidence assembly (P1)

**Scope (verify, docs-only):** run the full acceptance battery in one place —
SDK + harness suites, `check-extension-imports.py`,
`check-reference-extension.py`, `check-extension-scaffold.py` — and record a
criterion → command → outcome table in a testing evidence note. Include the
production conformance/reference suites, not just the fixture harness.
Record missing release-byte evidence honestly. Propose discovered gaps for
supervisor backlog seeding; the worker does not mutate GitHub.

**Acceptance:**
- all six epic criteria map to commands, exact head, outcomes, and explicit remaining limits;
- production versus fixture coverage is distinguished, including cancellation, provenance, scoped services/configuration, and denied effects;
- every residual gap has a supervisor-ready slice; no unmet criterion is marked proven.

**Depends on:** nothing (first slice).

### 2. `ext-sdk-manifest-preflight-parity` — Manifest preflight and harness parity (P1)

**Scope:** resolve G5 using the SDK as the normative manifest contract.
Add a shared differential corpus for SDK/harness validation, covering current
and future floors, prerelease extension versions, unknown authority, and the
real reference manifests. Delegate harness parsing to the SDK or make any
stdlib adapter enforce the same contract; preserve host-owned compatibility
negotiation under ADR-100526-9c55. No new schema or activation authority.

**Acceptance:**
- regression cases for the two reproduced disagreements fail before the fix;
- the harness refuses a range excluding its current supported contract before importing entrypoint code;
- the harness accepts extension versions supported by the normative SDK, or a deliberate restriction is documented and rejected consistently by author tooling;
- docs and tests distinguish structural JSON Schema success from semantic preflight success; unknown authority is never ignored;
- reference, scaffold, and SDK/harness suites pass without widening grants.

**Depends on:** slice 1 (records the divergent decisions and policy boundary).

### 3. `ext-sdk-contract-version-drift-guard` — Extension contract version drift guard (P1)

**Scope:** one cross-package conformance test (harness suite is the natural
home) asserting the three contract-version literals agree — or, if they are
*meant* to move independently, an explicit machine-checked policy seam that
says so. Document the bump procedure (who bumps which literal in which order)
adjacent to ADR-100526-9c55. No behavior change while the literals agree.

**Acceptance:**
- deliberately bumping one literal outside the agreed equality/compatibility policy fails CI;
- the bump procedure is documented and names the guarding test;
- SDK, host, and harness suites stay green.

**Depends on:** slices 1–2 (use the agreed validation policy/corpus).

### 4. `ext-sdk-published-wheel-smoke` — Release SDK wheel example smoke (P2)

**Scope:** a `release.yml` step after the `verify-wheel-imports.py` gate that
installs the **exact SDK wheel selected for publication** into a throwaway
venv and stages a copy of `examples/minimal-extension` from that release's
source revision. Reuse clean-environment mechanics, not a helper that
rebuilds/substitutes the wheel. Do not require examples to become wheel data.

**Acceptance:**
- the installed CLI validates the staged example outside the checkout with `PYTHONPATH`/`PYTHONHOME` cleared and private modules unimportable;
- a wheel missing the CLI/validator, or incompatible with the example, fails the gate (negative control);
- the evidence records wheel digest and fixture revision and distinguishes pre-publication artifact proof from any later public-index smoke;
- no SDK rebuild or alternate semantic validator can mask the selected wheel's behavior.

**Depends on:** slices 1–2 (coverage hole and preflight semantics settled).

### 5. `ext-sdk-public-surface-snapshot` — SDK public surface snapshot lock (P2)

**Scope:** a snapshot/lock test of the SDK's public surface — `__all__`
exports, the contract version, and the manifest schema field set — so any
addition or removal is a deliberate, review-visible diff with an explicit
update path, per ADR-100526-9c55's deprecation policy. Snapshot diffs live in
the SDK suite, not a generated doc.

**Acceptance:**
- adding an export or manifest field without updating the snapshot fails the
  SDK suite;
- the snapshot test names the contract-version consequence of each class of
  change (additive → minor; breaking → major) per ADR-100526-9c55;
- the shipped example keeps validating (no accidental schema break).

**Depends on:** slices 2–3 (settled schema and documented bump procedure).

### 6. `epic-938-closure-proof` — Epic 938 closure proof (P3)

**Scope:** after slices 1–5, re-run the aggregate battery, confirm every epic
checklist item cites executed evidence with zero residual criteria, and write
the closure handoff note (this is the executable form of #937 Gate A). No new
product code.

**Acceptance:**
- criterion → evidence table is complete and current on the final head;
- closure note recorded; epic ready for the owner's closure decision
  (closing the issue remains an owner action, never a worker action).

**Depends on:** slices 1–5.

## Priority rationale

P1 evidence and preflight/version guards protect the already-landed contract
before P2 release/surface hardening. The two reproduced G5 disagreements take
precedence over speculative scanner repairs. Slice 6 is P3 and must run last:
it is an owner-facing acceptance handoff, never issue closure or integration
approval. Registry/install, isolation backends, metering, and broader M9
families remain with sibling epics #939–#948, not this decomposition.
