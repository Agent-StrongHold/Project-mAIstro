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
