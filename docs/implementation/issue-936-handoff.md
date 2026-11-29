# Issue #936 bounded implementation / handoff

## Frozen scope

- Sole item: issue #936, branch `auto-936`, starting HEAD `a63f981751e7f94a82ebbf40ad1533c663ae9ecb`.
- Evidence snapshot: `/home/dev/maistro/jobs/6afb9f4f89064de49013d5de922ddfb8/dispatch-context.json`; no remote enumeration or mutations.
- Inspect the existing extension lifecycle, CLI tests, SDK contracts, and directly relevant ADRs. Make only a smallest independently validated change supported by observed behavior, with its inventory note if tests are added.
- Preserve `Goal -> Graph -> Run -> NodeRun -> Attempt`; no new execution or authorization authority, no ledger edits.

## Recovery and ambiguity

Initial `git log --oneline -20`, `git diff --stat`, and `git status --short` executed. Worktree exists and is clean, so the previous missing-worktree preflight blocker is resolved. Existing HEAD is a CLI assertion portability fix and will be retained. The supplied history records repeated runtime exhaustion without artifacts; this attempt will commit a bounded result rather than restart the whole milestone.

The assignment is a milestone with six broad exit conditions, not a single leaf implementation. Assumption: focused implementation plus explicit unverified milestone criteria is safer than inventing multiple platform contracts. No `check-*.log` files or prior result artifact were present in the supplied job directories at initial inspection; driver verification cannot be presumed.

## Progress

- Checked: 1; bounded repair done: 1; skipped: 0; unresolved milestone: 1. No new items started.
- Initial scoped extension/SDK/harness pytest command failed during collection: `ModuleNotFoundError: maistro_ext_harness`. `uv run` created a fresh worktree venv with base dependencies; this is an environment prerequisite, not evidence of a product defect. Next: sync dev extras and explicitly select the SDK/harness workspace packages.
- ADR-104 requires host-supplied contexts and canonical Invocation/Attempt attribution; ADR-100526-9c55 requires metadata-only compatibility checks. No competing authority will be introduced.
- Existing lifecycle-proof documentation explicitly excludes remove/disable/rollback and canonical provider/Agent routing. Those milestone exit conditions cannot be inferred from a green proof script.
- `uv sync --locked --extra dev` succeeded; rerunning scoped core-extension + SDK + harness tests passed (1043 tests).
- Reproduced install cancellation defect before production edits: `uv run pytest packages/maistro-core/tests/extensions/test_install_lifecycle.py -k cancelled_activation -q` failed both first-install and upgrade cases at the `FAILED` assertion (actual `INSTALLING`), logged in `/tmp/issue-936-cancellation-before.log`.
- Repaired only the host-loader cancellation branch in `service.py`: audit `INSTALLING -> FAILED`, preserve active pointer and grant, then re-raise `CancelledError`. No scheduling or cancellation authority added. The two event-synchronized tests also prove same-artifact retry, wrong-artifact refusal, and attribution.
- After repair, install lifecycle suite: 29 passed. Added test formatted; root `uv run ruff check .` and `uv run ruff format --check .` now both pass (3166 files formatted).
- Scoped core-extension + SDK + harness suites after repair: 1045 passed (`/tmp/issue-936-extension-after.log`).
- Lifecycle proof: 10/10 stages, 42/42 checks (`/tmp/issue-936-lifecycle-proof/lineage.json` and `.md`). This is a bounded proof, not complete milestone acceptance.
- `check-extension-imports.py`: one extension package, public-SDK-only imports. `check-reference-extension.py`: reference-greeter builds/tests in a clean environment.
- `check-suite-inventory.py --suite packages/maistro-core/tests`: 15478 collected, matches inventory including this change's +2 note; no duplicated evidence.
- `check-execution-lifecycles.py`: all 19 vocabularies classified, unchanged. `check-radon-baseline.py`: 137 reviewed hotspots, no new/regressed/improved/stale identities; no ledger edits.
- `uv run mypy packages/maistro-core/src/maistro/extensions/service.py`: no issues.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: 1326 reviewed identities, matching scan; no ledger edits.
- `uv run python scripts/check-doc-links.py`: 1936 Markdown files, zero broken links. `uv run python scripts/check-release-consistency.py`: passed. `git diff --check`: passed.
- `uv run pytest packages/maistro-core/tests/capabilities/test_container_wiring.py packages/maistro-core/tests/fitness/test_import_boundaries.py -x -q`: 7 passed. Retains the previously merged representative plugin/canonical RunStore proof.

## Acceptance audit of the frozen milestone

These are local executed results, not issue closure or integration approval.

| Exit condition | Evidence and disposition |
|---|---|
| Documented extension SDK around canonical public seams | Proven for current SDK: `packages/maistro-ext-sdk/README.md`, `docs/extensions/`, SDK tests in the 1045-pass battery, and clean-venv reference-extension gate. ADR-104 reference execution tests drive real Attempt/Invocation/Event services. |
| Third-party-style provider, connector/tool, Agent/Graph pack and UI/domain pack install without core edits | **UNVERIFIED as a complete set.** Only one out-of-tree reference package is covered by the clean-venv gate. The public SDK family vocabulary at `maistro_ext_sdk/manifest.py:120` lacks Agent/Graph/domain packs. This repair does not implement those families. |
| Signed, versioned, policy-governed registry/distribution lifecycle | Partial: signature/store conformance, trust, compatibility, authority, resolution, install tests and the 42-check proof pass. **UNVERIFIED for the complete lifecycle:** post-install removal/rollback explicitly excluded in `docs/extensions/lifecycle-proof.md`. |
| Compatibility/conformance tooling proves supported contracts | Proven for current supported contracts: SDK validation, host compatibility/preflight, and ext-harness suites all execute in the 1045-pass battery; public import and isolated wheel gates pass. Does not certify unsupported families. |
| Execution and data access observable and attributable | Partial: `test_extension_reference_execution.py` exercises canonical Attempts, Invocation correlation and Event provenance; cancellation repair additionally preserves install actor/scope/version/reason. **UNVERIFIED across all third-party families and deployment data-access paths.** |
| Public discover -> inspect -> authorize -> install -> invoke -> observe -> update/remove proof without parallel authority | Partial: lifecycle script proves 10/10 stages, 42/42 checks. **UNVERIFIED update/remove completion and deployed activation:** proof notes explicitly exclude remove; `container.py:2037` still composes `UnwiredExtensionLoader` by default. |

| Platform invariant | Executed evidence / boundary |
|---|---|
| No second universal execution runtime | Representative container capability test and ADR-104 canonical reference execution pass; lifecycle inventory unchanged. Arbitrary third-party-code safety is UNVERIFIED. |
| No second identity/authorization authority | Effective-authority, trust, scope and undeclared-effect refusal tests pass in extension battery; no new authority in this repair. All deployments/families UNVERIFIED. |
| No second memory/Event/Goal/Agent universe | Canonical reference Invocation/Event tests pass and proof's structural boundary passes. Complete ecosystem claim UNVERIFIED. |
| Manifest declares capabilities/effects/data/network/compatibility before activation | SDK validation, metadata-only compatibility and install preauthorization tests pass; docs and schema inspected. |
| Auditable, fail-closed install/upgrade, reversible where feasible | Install/trust/delta tests pass; new cancellation regression fails before repair and passes after it. Reversal/remove remain UNVERIFIED. |
| Publisher provenance survives install/execution/evidence | Signed-store restart proof and reference execution provenance tests pass independently. Full combined production path across all families UNVERIFIED. |
| Workspace/org allow/deny/scope/pin policy | Effective-authority, scope-containment, resolution/lock tests pass. Independent production deployment policy rollout UNVERIFIED. |
| Public contracts versioned/conformance-tested | SDK, compatibility and ext-harness suites pass. Unsupported families remain out of scope. |

## Changed files and next owner

- `packages/maistro-core/src/maistro/extensions/service.py`: cancellation audit and propagation only.
- `packages/maistro-core/tests/extensions/test_install_lifecycle.py`: two deterministic regression cases.
- `docs/testing/inventory-notes/936-cancelled-extension-install.md`: +2 core inventory delta.
- `CHANGELOG.md`: operator-observable cancellation fix.
- This handoff: frozen scope, actual commands, recovery diagnosis, acceptance limits.

Explicit limits: cleanup assumes one cancellation delivery and a functioning activation store. Repeated cancellation/process death, loader-side-effect rollback, and atomic persistent activation are not proven or introduced. The default container intentionally has no activation loader; this repair governs hosts supplying one, not a new product activation route. No full-tree pytest run (service-dependent collection outside scope), no Docker/services required, no remote mutations, no ledger/grant changes.

Next: the milestone owner must integrate and prove the missing family/install and post-install lifecycle surfaces through canonical contracts. Verdict for the whole milestone remains NEEDS-REPAIR, even though this bounded repair is validated and committed locally.

## Develop-sync resolution addendum (this round, branch `auto-936`)

The preserved develop sync conflict was resolved before verification: `origin/develop`
(`a231d3c08`) was merged into `auto-936` with the four conflicted paths resolved in
place (merge commit `ebaa004bf`). Resolutions: `CHANGELOG.md` keeps the #936
cancelled-install entry (develop had relocated the #1333/#338 entries later in the
same section); `extensions/service.py` unions the #936 cancellation-attribution
sentence with develop's #954 post-install lifecycle contract; the two CLI test
files keep this branch's `flat()` wrap-independent assertions and adopt develop's
extra lock-diagnostic assertions. The three NEEDS-REPAIR findings were then
re-audited against the merged tree with executed evidence:

1. **`docs/extensions/lifecycle-proof.md` remove/disable/rollback exclusion — RESOLVED by the sync.**
   The #954 post-install lifecycle landed on develop. The proof now drives all four
   operator verbs: `scripts/extension_lifecycle_proof.py` stage `disable-rollback-remove`
   (10 checks) plus `durable-restart` (5 checks) ran green in the full proof
   (13/13 stages, 62/62 checks, exit 0, `/tmp/issue-936-verify/lineage.json`), and
   `packages/maistro-core/tests/extensions/test_post_install_lifecycle.py`
   (39 tests) plus `test_lifecycle_proof.py` pass in the extension battery.
2. **`container.py` default activation loader "unwired" — VERIFIED AS DELIBERATE, not a defect.**
   `ensure_extension_install_service` composes `UnwiredExtensionLoader` on purpose:
   a deployment without an activation substrate must fail closed at activation
   ("installation fails closed ... instead of improvising code execution"), which
   matches M9 platform invariant 5. Hosts that own activation wire a real loader
   without core edits — the shipped `InProcessExtensionLoader`
   (`maistro/extensions/isolation.py`) is the trusted-tier loader keyed to an
   authorized publisher profile — and the lifecycle proof's `authorize-install` /
   `invoke-observe` stages prove install → invoke succeeds over a host-supplied
   loader. No repair made; the fail-closed default is the architecture.
3. **`maistro_ext_sdk/manifest.py` family vocabulary "lacks Agent/Graph/domain" — VERIFIED AS COVERED BY THE PACK CONTRACT, not a gap.**
   The closed `EXTENSION_FAMILIES` enum is the M9-A2 (#950) lifecycle vocabulary;
   each family must be bound to a lifecycle contract, so inventing enum values
   without contracts would violate the enum's own rule. Domain/Graph/Persona packs
   are the asset-bearing subtype that installs through the same governed machinery
   via `maistro.extensions.packs` (#966, 71 tests in `test_pack_contracts.py`,
   `pack_extension_view` → shared `evaluate_compatibility`), UI packs are the
   `renderer-plugin` family plus the M9-J2 reference gallery (root
   `tests/test_reference_gallery.py`: 20 passed, including
   `gallery-renderer-pack`), and provider/connector/tool external-style packages
   install independently per `test_m9e_family_install.py` (M9-E, #942). Exit
   condition "provider, connector/tool, Agent/Graph pack and UI/domain pack"
   reads as satisfied for the families the M9-F epic (#943) actually scopes
   (domain, Graph, Persona, UI); no separate Agent-pack family exists in the epic.

Executed validation on the merged head `ebaa004bf` (all green):

- `uv run ruff check .` / `uv run ruff format --check .`
- `uv run pytest packages/maistro-core/tests/extensions -q`: **1348 passed, 5 skipped**
- `uv run pytest packages/maistro-ext-sdk/tests packages/maistro-ext-harness/tests -q`: **420 passed**
- `uv run python scripts/extension_lifecycle_proof.py --out /tmp/issue-936-verify`: **PROVED 13/13 stages, 62/62 checks**
- `uv run python scripts/check-extension-imports.py`: ok (public-SDK-only imports)
- `uv run python scripts/check-reference-extension.py`: ok (clean-environment wheel gate)
- `uv run python scripts/check-suite-inventory.py`: ok, 21 suites match the recorded inventory
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: ok, 1210 identities
- `uv run python scripts/check-radon-baseline.py`: ok, 124 blocks
- `uv run mypy packages/maistro-core/src/maistro/extensions/`: no issues (39 files)
- `uv run pytest packages/maistro-core/tests/capabilities/test_container_wiring.py -q`: 5 passed
- `uv run pytest tests/test_reference_gallery.py -q`: 20 passed
- `uv run python scripts/check-execution-lifecycles.py`: 19/19 classified
- `uv run python scripts/check-doc-links.py`: all relative links resolve

Environment note: the inventory gate initially reported a gallery-suite collection
error (`ModuleNotFoundError: gallery_renderer_pack`) — the merged workspace added
the four gallery packages as members and a stale worktree venv lacked them;
`uv sync --locked --extra dev` installed them and the gate then passed. No test or
inventory edits were needed this round (no tests added; the merged baseline already
matches actual collection).
