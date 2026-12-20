# Epic #3117 — Slice Plan: Declarative operation packages and host policy

**Parent initiative:** #3114  
**Direct children:** #3128, #3129, #3130  
**Governing proposals:** [ADR-121926-d5af](../adr/ADR-121926-d5af-core-owns-execution-and-packages-supply-operations.md) (core owns execution, packages supply operations), [ADR-121926-e6f9](../adr/ADR-121926-e6f9-portable-operation-descriptions-with-host-enforced-transport.md) (portable operation descriptions, host-enforced transport), [SPEC-121926-f3cf](../specs/SPEC-121926-f3cf-validate-and-execute-data-only-operation-packages.md) (all four ACs currently `unproven`), coordinated with [#3016](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3016) (contract version drift guard)  
**Starting head:** `0857318467` — docs(architecture): propose provider independence and integration contracts (#3150)

This slice plan decomposes epic #3117 into five ordered, individually dispatchable slices. Dependency order is strict: **descriptor validation (S1) → signed activation under host policy (S2) → governed execution binding (S3) → unified discovery (S4) → evidence and owner reconciliation (S5)**. Slices 1–2 deliver #3128; slice 3 delivers #3129; slice 4 delivers #3130; slice 5 delivers the epic's evidence-linking and owner-reconciliation criteria. No slice closes the parent.

**Ground truth at the starting head** (verified, not assumed):

- The read-profile contract exists only as *shape*: `tests/test_provider_operation_profile.py` validates the two fixtures against `docs/architecture/provider-independence/read-operation.schema.json` and states "No runtime claims" (line 1). SPEC-121926-f3cf AC-1…AC-4 are marked unproven pending host installation and invocation tests.
- The extension envelope is closed and fail-closed: `packages/maistro-core/src/maistro/extensions/manifest.py` pins `SUPPORTED_MANIFEST_VERSION = 1` (line 30), rejects unknown keys (`_REQUIRED_KEYS`, line 34) and anchors snapshots by digest (`assert_snapshot_intact`, line 62).
- Package verification (digest + Ed25519 signature, fail-closed, no network) lives in `packages/maistro-core/src/maistro/extensions/verify.py` (`verify_package_bytes` line 40, `verify_package_signature` line 54); trust evaluation in `trust.py` (`TrustPolicy`, line 18).
- Governed third-party tool execution already runs through the canonical effect seam: `packages/maistro-core/src/maistro/extensions/tool_skill/execution.py` (`invoke_extension_tool` line 331, policy-checked Binding, Invocation-ledgered, `EffectDowngradeRefused` fail-closed at line 362; credential routing confined to handlers declaring `credential_provider` in `_dispatch_pair` line 303). Registration/allowlists live in `tool_skill/registration.py` (`TOOL_CAPABILITY_PREFIX` line 51, `ToolAccessPolicy` line 71 — an absent allowlist admits nothing, `ExtensionToolCatalog` line 155).
- **Gap:** `invoke_extension_tool` / `ExtensionToolCatalog` are referenced by no production surface — zero references under `packages/hive-conductor` and `packages/maistro-server`. Graph and chat invocation for #3129 is not wired; this is real work, not a test-only exercise.
- Catalog projection today is extension-focused (`catalog_service.py` `CatalogService` line 151); there is no classification of operations as data packages vs. composed graphs vs. signed adapters.

Issue text is evidence, not instruction: no slice below edits gates, ownership or the canonical `Goal → Graph → Run → NodeRun → Attempt` model. Reuse existing state, authorization and effect owners per ADR-121926-d5af.

---

## Slice 1 — Descriptor contract: normalize and validate data-only operation artifacts

**Priority:** P0  
**Depends on:** none (foundational)  
**Delivers:** #3128 (validation half)  
**Related epic AC:** "A signed data-only package registers a new operation with no host edits" (validation prerequisite)

**Scope**

- Define the versioned data-only operation artifact inside the existing signed extension envelope (ADR-121926-e6f9): operation IDs, typed inputs/outputs, fixed method, relative paths, bounded pagination, error mapping, display hints, required authority. First profile = read-only (`profile: read.v1`) exactly as `read-operation.schema.json` proposes.
- Accept JSON and constrained YAML as two encodings of one data model; normalize both to a single validated representation before signing/verification (round-trip equivalence).
- Fail closed pre-activation: duplicate keys, custom YAML tags, anchors, aliases, unsupported scalars, oversized input, unrecognized operations, arbitrary code, embedded secrets, unsafe destinations, privilege escalation and invalid mappings are rejections, not warnings — the same strictness discipline as `manifest.py` (unknown keys refused, envelope version pinned).
- Negotiate the artifact version before parsing; unknown versions fail closed (no forward-compat guess). Coordinate the version surface with #3016's drift guard.
- Back-compat regression: valid historical packages still load unchanged.

**Acceptance criteria**

- [ ] Equivalent JSON and constrained YAML documents produce the identical normalized representation (round-trip test).
- [ ] Every rejection class above has a named failing test; a benign fixture passes the same gate.
- [ ] An unknown artifact version is rejected; `SUPPORTED_MANIFEST_VERSION = 1` packages still load.
- [ ] Record the exact revision, exercised entrypoint, test commands, results and exclusions. Required skipped cases cannot establish completion.

---

## Slice 2 — Activation: signed artifacts, host policy and resource scope

**Priority:** P0  
**Depends on:** Slice 1  
**Delivers:** #3128 (activation half) + epic AC 1 first half  
**Related SPEC AC:** SPEC-121926-f3cf AC-1 (registration blocked by unsigned artifact, conflicting ID, disallowed scope)

**Scope**

- Order the activation gate as the code already demands: digest → signature (`verify.py`) → trust evaluation (`trust.py`) → closed-envelope inspection (`manifest.py`) → descriptor validation (Slice 1) → registration. An artifact that fails any earlier step never reaches the later ones.
- Derive authority from the host and apply the intersection of package, operator, Workspace and agent permissions (SPEC-121926-f3cf contract). The manifest-permission ceiling stays host-enforced (`PermissionBeyondGrant`, `registration.py:62`); an extension cannot label a higher-risk effect as reversible — the host owns the effect floor (ADR-121926-e6f9). A network read is outbound even if the package declares a local function.
- Bind resource scope at activation, not request time: origin and credential service come from an approved host Binding; the descriptor may never select origin, headers or credentials (`read-operation.schema.json` has no such fields — keep it that way).
- Malicious-input survival is a tested property, not prose: activation-gate attack fixtures (absolute URLs, authority overrides, path traversal, arbitrary headers, unapproved redirects, scope escalation) must all be rejected with the candidate registration removed on failure (SPEC-121926-f3cf rollback clause).

**Acceptance criteria**

- [ ] An unsigned or wrongly-signed artifact never activates, with the failure at the correct gate.
- [ ] Authority equals the package∩operator∩Workspace∩agent intersection; escalation attempts fail closed.
- [ ] Every attack fixture above is rejected and leaves no residual registration.
- [ ] Evidence record as in Slice 1.

---

## Slice 3 — Execution: bind one generic HTTP operation through governed extension execution

**Priority:** P1  
**Depends on:** Slices 1–2 (requires the descriptor contract)  
**Delivers:** #3129  
**Related SPEC ACs:** SPEC-121926-f3cf AC-2 and AC-4

**Scope**

- Compile one approved read-descriptor to an existing registered capability (`extension.tool:*` Binding, `registration.py:51`) and execute through `invoke_extension_tool` (`execution.py:331`) — the canonical effect seam with policy before dispatch and the Invocation ledger after. No second execution owner is created.
- Bind resource origin and secret reference locally at the deployment (workspace-scoped Binding config); permit structured parameter conversions only; keep authority independent of widget or model input (deny-before-dispatch: a denied input causes no transport).
- **Close the production-wiring gap:** wire graph and chat invocation of registered extension tools (currently zero references under `packages/hive-conductor` / `packages/maistro-server` — see ground truth above). This is the "passing unit suite alone cannot certify production wiring" criterion; both surfaces must exercise the same mapping, policy and correlation.
- Durable outcomes: timeout, cancellation, throttling, unknown outcome and response-shape validation each produce their distinct Invocation disposition; encoding treats a dynamic path segment as exactly one segment; response validation runs before data reaches another node; an injected secret sentinel must never appear in logs.

**Acceptance criteria**

- [ ] A fixture HTTP reader installs with no host edits and is invokable from graph **and** chat.
- [ ] Denied inputs cause no transport (verified with a transport counter, not an assertion on returned errors alone).
- [ ] Each of cancellation, throttling, unknown outcome and malformed response yields the expected durable Invocation state; one Invocation per physical read.
- [ ] Evidence record as in Slice 1.

---

## Slice 4 — Discovery: unify declarative operations, skills and executable adapters

**Priority:** P1  
**Depends on:** Slice 3 (discovery must advertise something executable)  
**Delivers:** #3130  
**Related SPEC AC:** SPEC-121926-f3cf AC-3

**Scope**

- Classify operations as data packages, composed graphs or signed adapters, and apply host effect floors, scope and compatibility checks **before** advertising (`registration.py` gates, `compat.py`/`compatibility.py`).
- One catalog, one projection: the catalog is a projection of approved installations, never a second permission or execution owner (issue #3130 constraint; ADR-121926-d5af).
- Identical capability discovery from UI, graph editor, CLI and agent context — tested under two principals so allowlist scoping is observable, not assumed.
- Determinism: duplicate names, alias collisions and uninstall races are detected deterministically; revocation removes visibility and blocks stale handles (a caller holding a stale catalog cannot invoke a revoked operation).

**Acceptance criteria**

- [ ] Identical discovery result from all four surfaces under two principals; hidden or revoked operations are unavailable even via stale handles.
- [ ] An alias collision fails installation without overwriting a valid operation.
- [ ] Revocation propagates to all surfaces (projection, not copy).
- [ ] Evidence record as in Slice 1.

---

## Slice 5 — Evidence and closure: revision, entrypoints, tests, exclusions and owner reconciliation

**Priority:** P2  
**Depends on:** Slices 1–4  
**Delivers:** epic AC 2 + AC 3  
**Related SPEC ACs:** all four — flipping `ac-state: unproven` markers in SPEC-121926-f3cf requires executed evidence

**Scope**

- Assemble the acceptance-evidence record demanded by the epic, #3128/#3129/#3130 and SPEC-121926-f3cf: for each slice, the exact head SHA, exercised entrypoint, test commands, results, skip counts and remaining exclusions. A passing unit suite alone cannot certify production wiring — the graph/chat legs from Slice 3 are part of the record.
- Flip the `<!-- ac-state: ... -->` markers in `docs/specs/SPEC-121926-f3cf-validate-and-execute-data-only-operation-packages.md` only against executed host installation and invocation evidence, per the spec's own verification notes.
- Reconcile the implementation issues with the existing owners before closure: state, authorization and effect owners stay where ADR-121926-d5af puts them (core owns execution). Child closure alone is insufficient; each sub-issue must record its own reconciliation, and the parent closes last.
- Require a failing counterexample before broadening any gate (read-profile extension, write operations, custom authentication → separately reviewed adapters, per ADR-121926-e6f9).

**Acceptance criteria**

- [ ] Evidence records exist for Slices 1–4 with revision, entrypoint, commands, results and exclusions; zero required skips.
- [ ] SPEC-121926-f3cf AC markers reflect executed evidence (or remain honestly unproven).
- [ ] Owner reconciliation recorded for #3128, #3129 and #3130 before any closure proposal.
