# Epic #940 decomposition — M9-C: extension compatibility, version negotiation, dependency resolution

Epic: [#940](https://github.com/Agent-StrongHold/Project-mAIstro/issues/940) (`epic:M9-C`, milestone M9, `priority:P3`).
Parent initiative: #937 ("governed extensible platform **without parallel authorities**").
Direct children: #955 (M9-C1), #956 (M9-C2), #957 (M9-C3) — all closed.

This is a decomposition plan, not an implementation. It supersedes the plan merged in
PR #2585 (`c79324b04c`, baseline `develop@6455195`); see
[Corrections to the superseded plan](#corrections-to-the-superseded-plan-pr-2585) — three of its
load-bearing "already landed and wired" claims do not hold on the current baseline, which changes
what the remaining work actually is.

## Governing decisions and dispatch reconciliation

- [ADR-100526-9c55](../adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md)
  governs metadata-only negotiation, required/optional features, and future-major removal targets.
  It deliberately separates the SDK from the host; slice 1 shares host internals and tests public
  contract parity without making the SDK import the host or widening its accepted syntax.
- [ADR-073126-c4e1](../adr/ADR-073126-c4e1-release-and-versioning-process.md) governs lockstep
  **package** versions, not the independent extension contract version. No slice equates the two.
- [ADR-082826-d9f5](../adr/ADR-082826-d9f5-durable-graph-store-as-canonical-projection.md) retains
  the canonical Run store as execution authority; resolver graphs are dependency data, not another
  scheduler. [ADR-105](../adr/ADR-105-provider-adapter-sdk.md) likewise requires canonical provider
  routing, egress, secrets, and Invocation evidence; resolving a package grants none of those.
- Frozen dispatch scope: #940 and its captured parent #937 / children #955–#957. No GitHub refresh
  is needed to recover from the earlier API-rate-limit failures. The existing planning files are
  salvage, not new work to replace. This round changes only them and the mandatory worker
  `ATTEMPT-RETRO.md`; it does not implement any slice or add tests/inventory debt.

## Baseline evidence (re-executed on `1d43ee233c`, 2026-12-11)

The original observations were made on `47fe63e702`; this round re-read the production seams and
re-ran every suite/gate/proof command below on the assigned head `1d43ee233c`. These are model-level
successes unless the cited call path proves lifecycle integration; they do not satisfy the epic.
No driver `check-*.log` files were supplied in this job directory.

### Landed models and inspection/proof surfaces — reuse, then wire into the lifecycle

| Surface | Where | Executed evidence on this baseline |
|---|---|---|
| Contract versioning + feature negotiation + deprecation lifecycle | `packages/maistro-core/src/maistro/extensions/compat.py` — `ContractRange`/`parse_contract_range` (:186/:280), `FEATURE_SUPPORTED → FEATURE_DEPRECATED → FEATURE_REMOVED` (:311-313), `_validate_deprecated_row` requires a `removal_target` (:389-392), `negotiate` (:689) | Six named core suites in the validation record below → **192 passed** |
| SDK half of the contract | `packages/maistro-ext-sdk/src/maistro_ext_sdk/contract.py`, `ranges.py` | `uv run pytest packages/maistro-ext-sdk/tests` → **147 passed** (see env note below) |
| Deterministic resolver + lock model | `packages/maistro-core/src/maistro/extensions/resolution.py` — `resolve_lock` (:860), `materialize_lock` (:1106), `ResolutionConflict` (:114), `DependencyCycle` (:122), `LockState.explain` (:328), `lock_digest` (:387) | `test_resolution.py`, `test_lock_reinstall.py`, `test_cli_lock.py` pass (inside the 192) |
| Upgrade preflight model | `packages/maistro-core/src/maistro/extensions/preflight.py` — data-only `TargetHostContract` (:266), `PreflightPolicy.STRICT` (:102), `PreflightReport.canonical_json` (:447), `run_preflight` (:699), `can_proceed = not (enabled_blockers and STRICT)` (:734) | `test_preflight.py` passes (inside the 192), incl. the version-transition matrix |
| Public-SDK import boundary, positive and negative | `scripts/check-extension-imports.py`; `tests/test_check_extension_imports.py:123`, `:393`, `:442` | `uv run python scripts/check-extension-imports.py` → `ok: 1 extension package(s) import only the public SDK`, exit 0; `uv run pytest tests/test_check_extension_imports.py -x -q` → **45 passed**, including private-import rejection, policy closure, and nonzero gate result |
| End-to-end install lineage | `scripts/extension_lifecycle_proof.py`, run by CI at `.github/workflows/formal-conformance.yml:160` | `PROVED: 13/13 stages, 62/62 checks`, exit 0 |

**Environment note (not a defect).** A base-deps-only sync fails exactly one ext-sdk test:
`test_scaffold.py::TestGeneratedImportsStayPublic::test_scaffolded_tool_project_runs_harness_conformance`
→ `ModuleNotFoundError: No module named 'maistro_ext_harness'`. That distribution arrives via the
root `dev` extra (`pyproject.toml:120`); after `uv sync --locked --extra dev` the suite is
**147 passed**. Slice runners must not read the base-deps failure as a regression.

### Gaps — the epic's acceptance is not yet reachable production behavior

| # | Gap | Evidence |
|---|---|---|
| G1 | **Disconnected compatibility decisions.** The install/activate/rollback path decides compatibility through `compatibility.py::evaluate_compatibility` (#953/M9-B2), not through the M9-C contract model. That evaluator checks only the platform API **major** match plus direct dependencies against the *currently active* set, with a range grammar of exactly `X.Y.Z`, `^X.Y.Z`, `*`. | `service.py:457` (install), `:808` (authority broadening), `:1323` (rollback); `compatibility.py:94-115` (evaluation), `:25-45` (`_range_satisfied` grammar), `:67-91` (`evaluate_platform_compatibility`). `negotiate` has no production caller outside the CLI inspect command (`cli/_extensions.py:655`). |
| G2 | **Install performs no dependency resolution and persists no lock state.** `resolve_lock`/`materialize_lock` have no production caller at all — they are re-exported (`extensions/__init__.py:456-457`) and pinned in the dead-code exemption list (`packages/maistro-core/src/_vulture_whitelist.py:81`). So "install resolves a deterministic dependency set", "cycles … are rejected", and "lock state is inspectable/reproducible" hold only in unit tests. | `grep -rn "resolve_lock\|materialize_lock" packages/*/src` → definitions, docstrings, `__init__` re-exports only. `grep -n "LockState\|lock_state" service.py store.py` → no matches. No cycle detection in `compatibility.py`. |
| G3 | **`maistro upgrade` never consults extensions.** Its `preflight()` validates install-manifest shape (archive `source_url`/ref, container image, compose capability) and nothing else, so "MAIstro upgrades can identify incompatible installed extensions before cutover" requires an operator to remember a separate command. | `grep -n "extension" packages/maistro-core/src/maistro/cli/_upgrade.py` → no matches; `_upgrade.py:346-375` (`preflight`), `:275` (`_UpgradeError`). `run_preflight`'s only production caller is `cli/_extensions.py:874`. |
| G4 | **Five independent version-range grammars** in first-party `src`, so "compatible" can mean different things in different modules. | `compat.py:186/:280`, `compatibility.py:25`, `preflight.py:180/:246`, `semver.py:84/:175`, `maistro_ext_sdk/ranges.py:37/:86` |
| G5 | **The CI lifecycle proof has zero M9-C coverage.** Its 13 stages are `build-catalog, distribution, discover, inspect, authorize-install, invoke-observe, denials, update-fence, canonical-execution, catalog-integrity, disable-rollback-remove, durable-restart, canonical-truth-boundary` — none exercises resolution, conflict/cycle rejection, lock reproducibility, or preflight. | `lineage.json` stage names from the executed run above |
| G6 | **Inherited evidence omission, not a missing rejection mechanism.** The earlier plan overlooked the existing negative import-gate tests. They already reject private imports, incomplete first-party classification, and bad trees with exit 1. Slice 6 now records/reuses that proof and checks any residual integration gap, rather than rebuilding the gate. | `tests/test_check_extension_imports.py:123` (mutated reference extension), `:393` (classification closure), `:442` (bad-tree `main()`); **45 passed** this round |

## Corrections to the superseded plan (PR #2585)

The merged plan told implementers "do not re-implement #955/#956/#957; their surfaces are landed
and verified" and scoped every slice to *recording executed evidence* for code it described as
already wired in. Three of its factual claims are wrong on this baseline:

1. **"wired into `catalog_service.py` / `catalog_json.py`"** — false. Those modules import only the
   catalog *types*: `catalog_service.py:25` and `catalog_json.py:52` pull in `CatalogEntry`,
   `ExtensionCatalog`, `ExtensionDependency`. `resolve_lock` appears in `catalog_json.py` only inside
   docstrings (`:10`, `:94`). `CatalogService` exposes catalog read/write/list only
   (`get_catalog`, `set_catalog`, `list_extensions`, `get_extension_versions`,
   `get_extension_version`) — no install or resolve seam.
2. **"CLI lock/explain"** as a resolution seam — false. `cli/_extensions.py:104` imports only
   `LockFormatError, LockState`; `maistro extensions lock`/`explain` *read a user-supplied lock
   file*. No command resolves.
3. **Proof-only framing** — following it would certify G1–G3 as satisfied, because each bullet has a
   green unit suite while no production path reaches the code under test.

Retained from it: the lifecycle-proof gap (its slice 5 → slice 5 here) and convergence record
(its slice 6 → slice 7 here). The private-import slice (its slice 4 → slice 6 here) is narrowed to
reuse existing negative tests, discovered and executed in this round; the earlier G6 claim was too
broad. The counts "147 ext-sdk + 192 core M9-C tests" and "13/13 stages, 62/62 checks" reproduce.

## Slice plan (dependency order)

Every slice that adds tests must include a matching
`docs/testing/inventory-notes/<name>.md` with `inventory-delta:` front matter. Behavioral acceptance
must run through the production lifecycle/CLI seam and include failure cases, not only pure-model
unit tests. No slice changes quality ledgers or grants as part of ordinary implementation.

Priority rationale: the epic is `priority:P3` and its children were P2. The three slices that close
a *reachable-behavior* gap on an epic acceptance bullet (2, 3, 4) are P1; refactors and proof
surface are P2; hygiene and the closeout record are P3. Nothing is P0 — no slice blocks a release
gate today, they block the epic's own acceptance.

```
1 grammar ──▶ 2 compat authority ──▶ 3 install resolution+lock ──▶ 4 upgrade preflight ──▶ 5 proof stages ──▶ 7 convergence
6 import-boundary proof (independent) ────────────────────────────────────────────────────────────────────▶ 7
```

### 1. `m9c-version-grammar-consolidation` — P2

Reconcile G4: one host comparison engine with explicit input profiles, so wiring cannot silently
change the meaning of "compatible". Reuse `semver.py` (`SemVer` :53, `VersionRange` :84,
`parse_range` :175) where profiles permit; `compat.py`, `preflight.py`, and `compatibility.py`
delegate without losing their public validation boundaries. `maistro_ext_sdk/ranges.py` stays
separate **by design** — the SDK must not import the host — with a conformance matrix covering
contract-profile parity and explicitly documented differences from dependency syntax.

- **Scope:** consolidate numeric comparison and comparator parsing behind explicit grammar profiles,
  not one permissive union of today's syntax. Contract ranges and dependency ranges are different
  public inputs: `compat.py:180` accepts five comparators; `preflight.py:246` also accepts `!=`;
  `semver.py:150` accepts bare pins and `*`; `compatibility.py:25` additionally accepts caret floors.
  Preserve these boundaries until an explicit documented migration reconciles them. The SDK remains
  dependency-free; compare SDK/host **contract-profile** behavior, not SDK/dependency grammar identity.
- **Acceptance:** one host comparison engine with explicit, tested input profiles; a table pins each
  profile's accepted/rejected strings and matching semantics (including whitespace, leading zeros,
  caret, wildcard, bare pin, and `!=`). SDK/host contract-profile parity fails on drift; widening an
  input grammar requires an explicit contract decision and migration tests, not a refactor side effect.
  Unknown operators fail closed; the 192 core + 147 ext-sdk regression tests stay green.
- **Depends on:** nothing. **Blocks:** 2, 3.

### 2. `m9c-single-compat-authority` — P1

Close G1: the install/activate/rollback path decides compatibility through the M9-C contract model,
and `compatibility.py` stops being a second authority — it is either deleted or reduced to a thin
adapter that calls `compat.negotiate`. Contract ranges, feature negotiation, and deprecation status
then bind installs, not just `maistro extensions compat` output. This is the slice #937's
"without parallel authorities" rule actually requires.

- **Scope:** `service.py:457` (install), `:808` (authority broadening), `:1323` (rollback) evaluate
  through the single authority; the REJECTED reason strings stay actionable and name the declared
  range plus the host contract version; runtime health projection (#978) keeps agreeing with
  install-time evaluation, which `evaluate_platform_compatibility`'s docstring already promises.
  Bind `ExtensionCompatMetadata` to the verified manifest snapshot (with explicit migration handling
  for older manifests); a caller-supplied sidecar cannot override the authorized bytes. Persist the
  negotiated report and enforce its effective feature set without bypassing permission checks.
- **Acceptance:** an extension whose declared contract range excludes the host, or which requires a
  `removed` feature, is REJECTED **before activation** with the exact conflict named; an extension
  using a `deprecated` feature installs and reports the deprecation and its `removal_target`;
  unavailable optional features produce an explicit degraded report and remain unavailable at
  runtime. A lifecycle test proves rejection happens before the loader is called, with metadata
  derived from the same verified snapshot on inspection, activation, and rollback; structural tests
  prevent independent contract decisions outside the authority. Compatibility does not depend on
  the MAIstro application patch version or on private module paths.
- **Depends on:** 1. **Blocks:** 3, 4.

### 3. `m9c-install-resolution-lock` — P1

Close G2 — the epic's headline bullet. Install resolves the transitive dependency set through
`resolve_lock`, or fails with an actionable `ResolutionConflict`/`DependencyCycle` before activation,
and the resulting `LockState` is persisted with the install record so it can be inspected and
reproduced. `materialize_lock` becomes the reinstall path: it recreates the same extension set or
fails explicitly when an artifact is unavailable.

- **Scope:** resolver call site in the install **and update** paths; durable lock storage next to
  the existing install store (`store.py`/`sqlite_store.py`); `maistro extensions lock`/`explain`
  read the *persisted* lock by default (explicit file path still supported); the
  `_vulture_whitelist.py:81` exemption is removed once `resolve_lock` has a real caller.
  Resolution selects candidates only: every selected dependency must pass the existing scoped
  trust, policy, permission-delta, and explicit authorization lifecycle before its loader runs.
  Revalidate the selected snapshot before activation; a changed digest, catalog, or active dependency
  must fail explicitly or require fresh inspection/authorization, never silently re-resolve a grant.
- **Acceptance:** identical catalog + manifests produce byte-identical lock JSON and the same
  `lock_digest` across processes; a required-dependency conflict and a dependency cycle are both
  rejected before activation with the conflicting constraint named; optional dependencies never
  become required authority and a failed optional branch is recorded as skipped, not as an error;
  `explain` names why each selected version won; restart/reinstall from persisted lock recreates the
  same set or fails explicitly on a missing artifact; every lock entry carries version/digest/source
  identity. Integration tests prove denied/untrusted dependencies never invoke the loader, cross-scope
  grants are unusable, and update/restart cannot reuse a grant for changed bytes. Lock selection is
  not authorization and cannot introduce an alternate activation path.
- **Depends on:** 1, 2. **Blocks:** 4, 5.

### 4. `m9c-upgrade-preflight-wiring` — P1

Close G3: `maistro upgrade` evaluates installed extensions against the target host contract before
cutover, using `run_preflight` over the persisted lock state from slice 3. The target enters as data
(`TargetHostContract`) — the new host version is never imported to decide compatibility.

- **Scope:** an extension-compatibility phase in `cli/_upgrade.py`'s `preflight()`; policy flag
  exposing `PreflightPolicy.PERMISSIVE`/`STRICT`; operator-visible report naming compatible,
  deprecated, migration-required, and blocking extensions with exact conflicts, removal targets,
  and migration guidance; `PreflightReport.canonical_json` written as an artifact. Missing/corrupt
  installed lock state or unavailable target metadata fails explicitly before cutover, never as an
  empty "all compatible" report.
- **Acceptance:** under STRICT the upgrade aborts while any **enabled** blocking extension remains,
  and a disabled extension cannot block; warnings and hard blockers are reported distinctly; the
  report is reproducible from installed lock state (byte-identical `canonical_json` across re-reads);
  the preflight runs without activating or importing the target host version; the representative
  version-transition matrix in `test_preflight.py` still passes against the wired path.
- **Depends on:** 2, 3. **Blocks:** 5, 7.

### 5. `m9c-lifecycle-proof-compat-stages` — P2

Close G5: extend `scripts/extension_lifecycle_proof.py` with M9-C stages so the artifact CI publishes
(`formal-conformance.yml:160`) proves the epic's lineage end-to-end rather than only the M9-B install
lifecycle. Stages: deterministic re-resolution from persisted lock; one required-dependency conflict
and one cycle rejected before activation; lock reproducibility (`lock_digest` stable across a
restart); a preflight evaluation against a target contract with STRICT refusal.

- **Scope:** new stages plus `lineage.json`/`lineage.md` entries; reuse the fixtures and expectations
  established by slices 2–4 rather than inventing parallel ones.
- **Acceptance:** the proof runs green (`PROVED: N/N stages, M/M checks`) with the new stages present
  in `lineage.json`; each new stage fails when its production behavior is deliberately broken
  (e.g. bypass resolver conflict detection or strict preflight refusal in an isolated local mutation),
  rather than merely inverting a test assertion. Stage/check counts in this document's baseline
  table are updated to the new totals; every added test has an inventory-delta note.
- **Depends on:** 3, 4. **Blocks:** 7.

### 6. `m9c-private-import-boundary-proof` — P3

Close the G6 evidence omission and the epic bullet "no extension gets compatibility by importing
private implementation details": reuse the existing positive/negative gate tests and metadata-only
compatibility tests, recording how those proofs cover the production boundary.

- **Scope:** run `tests/test_check_extension_imports.py` and reuse its mutated reference extension,
  classification-closure, and gate-exit tests; reuse `test_compat.py`'s metadata/no-import proofs.
  Record pass/fail exit behavior and identify only residual gaps (for example an actual newly
  discovered unclassified root fixture), adding a test only when existing coverage does not prove
  that behavior. Independent of slices 1–5; may land any time.
- **Acceptance:** executed gate tests show both directions with exit codes 0/1; private imports
  cannot change compatibility; every first-party import root is classified exactly once. Existing
  coverage is cited rather than duplicated; residuals must have concrete failing evidence.
- **Depends on:** nothing. **Blocks:** 7.

### 7. `m9c-epic-convergence` — P3

Consolidate per-bullet executed evidence from slices 1–6 into one epic-closeout record under
`docs/testing/`, mapping each of the epic's six acceptance bullets to a named run on the
then-current baseline, and reconcile any defect the earlier slices recorded. Confirm deprecation
timelines are machine-readable with a removal target and carry test coverage.

- **Scope:** documentation of executed evidence plus bounded repair of anything the reconciliation
  surfaces; no new feature work. Re-verify rather than inherit: no bullet may be marked satisfied by
  pointing at a child issue's closed state or at an earlier attempt's claim.
- **Acceptance:** all six epic acceptance bullets map to an executed run; G1–G6 are each closed or
  explicitly recorded as residual with an owner-visible reason; any residual that leaves an epic
  acceptance bullet unmet blocks a completion claim. This file's baseline section is updated to the
  closing baseline; the record is handed to the owner for acceptance review, never automatic closure.
- **Depends on:** 1–6.

## Epic acceptance coverage and current validation

| Epic acceptance bullet | Planned closure | Current evidence / status |
|---|---|---|
| Deterministic install set or actionable conflict | 1–3, 5 | Resolver model tests pass; production resolver callers absent (G2), **unmet** |
| Reject cycles and incompatible constraints | 1–3, 5 | `test_resolution.py` passes; lifecycle integration **unmet** |
| Inspectable/reproducible lock | 3, 5 | `test_lock_reinstall.py` / `test_cli_lock.py` pass; durable lifecycle lock **unmet** |
| Identify incompatible extensions before host cutover | 4, 5 | `test_preflight.py` passes; upgrade wiring absent (G3), **unmet** |
| Deprecation timelines and tests | 2, 4, 7 | `test_compat.py` tests future-major removal targets; lifecycle reporting **unmet** |
| No compatibility through private imports | 6, 7 | Import gate and its 45 positive/negative tests pass; `test_compat.py` proves metadata-only negotiation |

Executed this round after `uv sync --locked --extra dev`:

- `uv run pytest packages/maistro-ext-sdk/tests -x -q` → 147 passed.
- `uv run pytest` with the six explicit paths under `packages/maistro-core/tests/extensions/`:
  `test_compat.py`, `test_cli_compat.py`, `test_resolution.py`, `test_lock_reinstall.py`,
  `test_cli_lock.py`, `test_preflight.py`, then `-x -q` → 192 passed.
- `uv run pytest tests/test_check_extension_imports.py -x -q` → 45 passed.
- `uv run ruff check .` / `uv run ruff format --check .` → exit 0 (7928 files formatted;
  existing malformed-noqa warnings only).
- `uv run python scripts/check-extension-imports.py` → exit 0.
- `uv run python scripts/extension_lifecycle_proof.py --out /tmp/epic-940-0e233f32-proof`
  → 13/13 stages, 62/62 checks; `lineage.json` confirms the G5 stage list.
- `uv run python scripts/check-doc-links.py` → 3974 Markdown files, zero broken links.
- An inline JSON/Markdown contract check verified seven unique kebab slugs, exact `{slug,title,p}`
  keys, permitted priorities, matching slice order, and scope/acceptance/dependencies for each item.
  A source call-site scan independently confirmed G2/G3 rather than inferring them from test counts.

These checks validate the **decomposition handoff**, not completion of the epic or merge approval.
No new tests were added, so no inventory-delta note is required in this documentation-only lane.

## What this plan deliberately does not do

- It does not extend the epic's scope and introduces no new authority, scheduler, Goal store, or
  event authority. The canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` model and #937's
  no-parallel-authorities rule are constraints every slice inherits — slice 2 exists precisely to
  remove a parallel authority, not to add one.
- It does not treat a child issue's closed state, or the superseded plan's "already wired" claims,
  as acceptance proof. Where this document says a surface is landed, it was re-executed on
  `1d43ee233c`; where it says a bullet is unmet, the gap has a `file:line` citation above.
- It does not weaken a gate. Slice 3 removes a dead-code exemption only after the code has a real
  caller; slice 6 makes an existing gate prove more, never less.

## Slug mapping from the superseded plan

| PR #2585 slug | Disposition |
|---|---|
| `m9c-resolution-lock-closeout` | **Retargeted** → `m9c-install-resolution-lock` (proof-only scope was unachievable: nothing to prove against, G2) |
| `m9c-negotiation-deprecation-closeout` | **Retargeted** → `m9c-single-compat-authority` (negotiation was never the install authority, G1) |
| `m9c-upgrade-preflight-closeout` | **Retargeted** → `m9c-upgrade-preflight-wiring` (upgrade path ignored extensions, G3) |
| `m9c-private-import-boundary-proof` | **Narrowed** → reuse existing negative tests and record boundary evidence (G6 omission corrected) |
| `m9c-lifecycle-proof-compat-stages` | **Retained** (unchanged intent; still open, G5) |
| `m9c-epic-convergence` | **Retained** (unchanged intent) |
| — | **New:** `m9c-version-grammar-consolidation` (G4, prerequisite for 2 and 3) |

None of the superseded slugs were seeded into `BACKLOG.md` or opened as issues
(`grep -rl` over the repo finds them only inside these two planning files), so retargeting them
orphans no tracked work.
