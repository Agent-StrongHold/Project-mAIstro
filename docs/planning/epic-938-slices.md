# Epic #938 slice plan — [EPIC M9-A] public extension SDK, manifest, and canonical extension contract

Decomposition of [epic #938](https://github.com/Agent-StrongHold/Project-mAIstro/issues/938)
(initiative [#937](https://github.com/Agent-StrongHold/Project-mAIstro/issues/937),
milestone M9) into supervised slices. Machine-readable form:
[`epic-938-slices.json`](epic-938-slices.json).

## State of the epic at decomposition time

The epic's three GitHub children are **closed** and their work has landed as
CI-gated implementations, not claims:

| Child | Landed as |
|---|---|
| #949 (M9-A1, SDK + manifest schema) | `packages/maistro-ext-sdk` — `contract.py` (literal `EXTENSION_CONTRACT_VERSION = "1.0.0"` independent of the lockstep package version), `manifest.py` + `validation.py` (strict manifest validation that never imports extension code; import-bomb tripwire tests in `tests/test_out_of_tree_validation.py`), `cli.py` (`maistro-ext-sdk validate|schema|new`) |
| #950 (M9-A2, context + lifecycle, least authority) | `packages/maistro-ext-harness` — `grants.py` (declaration → grant resolution; hosts may grant less than declared, never more), `context.py`, `lifecycle.py`, `runner.py`; stdlib-only host |
| #951 (M9-A3, public-only imports + reference docs) | `scripts/check-extension-imports.py` (static gate), `scripts/check-reference-extension.py` (physical gate: wheel build + fresh venv + staged tests), `scripts/check-extension-scaffold.py` (scaffold → build → conform → certify → sign → verify, 5 family templates), `docs/extensions/*` (authoring guide, manifest reference, lifecycle + capability examples) |

Host-side contract versioning / feature negotiation / deprecation policy lives
in `packages/maistro-core/src/maistro/extensions/compat.py` per
[ADR-100526-9c55](../adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md).

### Executed evidence for the landed state (this decomposition lane, local run)

- `uv run pytest packages/maistro-ext-sdk/tests packages/maistro-ext-harness/tests -q` → **420 passed**.
- `python3 scripts/check-extension-imports.py` → `ok: 1 extension package(s) import only the public SDK`.
- `python3 scripts/check-reference-extension.py` → `ok: reference-greeter builds and tests in a clean environment`.
- `python3 scripts/check-extension-scaffold.py` → `Scaffold gate passed: 5 family template(s) scaffolded, built, tested, conformed, certified, signed, verified (and the negative control refused)`.
- `release.yml` builds `maistro-ext-sdk` in `PUBLISH_SET` and install+import-checks it from a clean venv (`scripts/verify-wheel-imports.py`).

### Epic acceptance criteria → current coverage

1. *one minimal external package can be built outside the MAIstro repo* → `check-extension-scaffold.py` + `check-reference-extension.py` (CI-gated in `ci.yml`).
2. *manifest is machine-validatable before loading code* → `maistro_ext_sdk.validate_extension_dir` + import-bomb tripwires.
3. *public API surface separately versioned from internal modules* → `contract.py` literal + `test_import_hygiene.py`; policy per ADR-100526-9c55.
4. *extension code cannot receive undeclared authority merely by importing SDK objects* → `grants.py` (`resolve_grants` + `GrantPolicy` can only shrink).
5. *conformance tests fail on private-internal dependency or undeclared capability use* → harness `security.py` (`PUBLIC_SDK_ROOTS`), `certification.py`, `tests/test_security_scan.py` / `test_certification.py`.
6. *SDK examples work from a clean published/installable environment* → clean-venv fixtures run against **checkout-built** wheels in CI; the release gate only import-checks the published wheel and never runs the shipped example through it (residual gap → slice 3).

### Residual gaps this plan closes

- **G1 — contract-version drift.** The extension contract version exists as
  three independent literals with no cross-check:
  `maistro_ext_sdk.contract.EXTENSION_CONTRACT_VERSION`,
  `maistro.extensions.compat.CONTRACT_VERSION`, and
  `maistro_ext_harness.contract.CONTRACT_VERSION` (all `"1.0.0"` today). One
  bumped without the others silently splits the contract.
- **G2 — release-artifact example proof.** Epic acceptance 6 is proven from
  checkout-built wheels; the published/release wheel bytes are never asked to
  validate the shipped example.
- **G3 — public-surface governance is policy-only.** Nothing fails in CI when
  `maistro_ext_sdk.__all__` grows silently; ADR-100526-9c55 governs intent,
  not practice.
- **G4 — no assembled epic-level evidence.** The six criteria are each gated
  somewhere, but no single recorded run maps criterion → executed command →
  outcome, which is what closing the epic (and #937 Gate A) needs.

## Slices (dependency order)

### 1. `epic-938-acceptance-evidence` — Epic 938 acceptance evidence assembly (P1)

**Scope (verify, docs-only):** run the full acceptance battery in one place —
SDK + harness suites, `check-extension-imports.py`,
`check-reference-extension.py`, `check-extension-scaffold.py` — and record a
criterion → command → outcome table in `docs/testing/inventory-notes/`. File
any newly discovered gap as a backlog item feeding slices 2–4.

**Acceptance:**
- all six epic criteria each cite one executed command and its outcome;
- every residual gap found is filed, none silently dropped.

**Depends on:** nothing (first slice).

### 2. `ext-sdk-contract-version-drift-guard` — Extension contract version drift guard (P1)

**Scope:** one cross-package conformance test (harness suite is the natural
home) asserting the three contract-version literals agree — or, if they are
*meant* to move independently, an explicit machine-checked policy seam that
says so. Document the bump procedure (who bumps which literal in which order)
adjacent to ADR-100526-9c55. No behavior change while the literals agree.

**Acceptance:**
- deliberately bumping one literal without the others fails CI;
- the bump procedure is documented and names the guarding test;
- SDK, host, and harness suites stay green.

**Depends on:** slice 1 (evidence run confirms the current literal values).

### 3. `ext-sdk-published-wheel-smoke` — Published SDK wheel example smoke (P2)

**Scope:** a `release.yml` step after the `verify-wheel-imports.py` gate that
installs the built `maistro-ext-sdk` wheel into a throwaway venv and validates
the **shipped** `examples/minimal-extension` through the installed CLI — the
same shape as `scripts/check-reference-extension.py`, executed on release
artifact bytes rather than a checkout.

**Acceptance:**
- a release wheel that omits the example, or whose validation behavior breaks
  it, fails the release gate;
- the smoke reuses the existing fixture shape (no new validation logic).

**Depends on:** slice 1 (documents the coverage hole this closes).

### 4. `ext-sdk-public-surface-snapshot` — SDK public surface snapshot lock (P2)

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

**Depends on:** slice 2 (bump procedure must exist before the snapshot can
reference it).

### 5. `epic-938-closure-proof` — Epic 938 closure proof (P3)

**Scope:** after slices 1–4, re-run the aggregate battery, confirm every epic
checklist item cites executed evidence with zero residual criteria, and write
the closure handoff note (this is the executable form of #937 Gate A). No new
product code.

**Acceptance:**
- criterion → evidence table is complete and current on the final head;
- closure note recorded; epic ready for the owner's closure decision
  (closing the issue remains an owner action, never a worker action).

**Depends on:** slices 1–4.

## Priority rationale

The epic is labeled `priority:P3`, but its children shipped at P2 and the two
P1 slices here are cheap, protective of already-landed guarantees (G1 can
silently split the contract that every M9 family builds on; G4 is the epic's
own close-out), and unblock the P2/P3 hardening. Slice 5 is deliberately P3:
it is pure evidence assembly and must run last.
