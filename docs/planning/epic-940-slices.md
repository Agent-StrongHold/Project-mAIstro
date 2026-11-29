# Epic #940 decomposition — M9-C: extension compatibility, version negotiation, dependency resolution

Epic: [#940](https://github.com/Agent-StrongHold/Project-mAIstro/issues/940) (`epic:M9-C`, milestone M9, priority P3).
Parent initiative: #937. This is a decomposition plan, not an implementation: it splits the
epic's remaining work into seeded, independently verifiable slices.

## Baseline evidence (observed on `develop@6455195`, 2026-11-29)

The three direct children are **closed** and their production surfaces exist on this baseline.
Do not re-implement them; the slices below close the epic's own acceptance contract on top of
what landed:

| Child | Landed surface | Verified on baseline |
|---|---|---|
| #955 (M9-C1) | `packages/maistro-core/src/maistro/extensions/compat.py` (`negotiate`, deprecation statuses `supported → deprecated → removed` with enforced future-major `removal_target`); SDK half in `packages/maistro-ext-sdk/src/maistro_ext_sdk/contract.py` + `ranges.py`; CLI `maistro extensions compat` | `test_compat.py`, `test_cli_compat.py`, `test_contract_version.py`, `test_manifest_contract.py` pass (147 ext-sdk + 192 core M9-C tests) |
| #956 (M9-C2) | `packages/maistro-core/src/maistro/extensions/resolution.py` (deterministic `resolve_lock`, no-backtracking `ResolutionConflict`, `DependencyCycle` before any lock, optional branches never gain authority, `LockState.explain`, `materialize_lock`); wired into `catalog_service.py` / `catalog_json.py`; CLI lock/explain | `test_resolution.py`, `test_lock_reinstall.py`, `test_cli_lock.py` pass |
| #957 (M9-C3) | `packages/maistro-core/src/maistro/extensions/preflight.py` (data-only `TargetHostContract`, `PreflightReport.canonical_json` reproducible, STRICT policy refuses while enabled blockers remain); CLI `maistro extensions preflight`; representative version-transition matrix in `test_preflight.py` | passes; matrix runs under CI pytest |
| (M9-A boundary) | `scripts/check-extension-imports.py` closed namespace policy | gate passes on this baseline |

End-to-end: `python scripts/extension_lifecycle_proof.py` — **13/13 stages, 62/62 checks**
(B1/B2 install lifecycle, digests, update fences, rollback, restart). Note the proof's stages
cover the M9-B install lifecycle; it has **no dedicated M9-C stage** for re-resolution,
conflict/cycle rejection, or upgrade preflight — that gap is slice 5.

## Slice plan (dependency order)

### 1. `m9c-resolution-lock-closeout` — P2

Prove the epic acceptance bullets that #956 owns, against the production install path (not
just module-level units): deterministic dependency set or actionable conflict; cycles and
incompatible constraints rejected before activation; lock state inspectable and reproducible
(records carry version/digest/source identity; identical catalog + manifests → identical
lock; restart/reinstall from lock recreates the same set or fails explicitly; optional
dependencies never silently become required authority; `explain` names why each version was
selected).

- **Scope:** run and record executed evidence for `resolve_lock`/`materialize_lock` via the
  catalog service seam and CLI (`maistro extensions` lock/explain commands); degenerate
  paths included (duplicate-version catalogs, absent artifacts, optional-branch failures).
- **Acceptance:** every bullet above has a named test or proof run on the then-current
  baseline; any defect found is repaired under this slice or recorded explicitly in the
  closeout note (docs/testing/) — never silently skipped.

### 2. `m9c-negotiation-deprecation-closeout` — P2

Prove the #955 bullets the epic restates: compatibility decided from manifest/SDK metadata
before code import; optional features degrade explicitly (absent from the granted set);
unsupported major/minor combinations fail with actionable reasons naming the declared range
and host contract version; deprecations carry machine-readable status and a removal target
that must be a future contract major (support window enforced by construction); compatibility
does not depend on application patch version or private module paths.

- **Scope:** executed evidence over `compat.py` + SDK `contract.py`/`ranges.py`, plus the
  range parser's fail-closed behavior on unknown operators.
- **Acceptance:** per-bullet executed evidence, including the negative paths (unknown range
  grammar fails closed; removed-capability manifests get the migration pointer, not a bare
  unknown-feature error).

### 3. `m9c-upgrade-preflight-closeout` — P2

Prove the #957 bullets the epic restates: a target upgrade is evaluated without activating
the new host version (the target enters as data — `TargetHostContract` — never as imported
code); incompatible extensions are named with the exact contract/dependency conflict;
warnings and hard blockers are distinct; under STRICT policy the upgrade cannot proceed while
blocking extensions stay enabled; the report is reproducible from installed lock state
(`canonical_json` byte-identical across re-reads).

- **Scope:** executed evidence for `run_preflight`/`PreflightReport` from a persisted lock
  store, including the representative version-transition matrix on the then-current baseline.
- **Acceptance:** per-bullet executed evidence; the strict-policy refusal and the
  disabled-extension-cannot-block rule are both covered. Depends on slice 1 (lock-state
  semantics are the preflight input).

### 4. `m9c-private-import-boundary-proof` — P3

Prove "no extension gets compatibility by importing private implementation details": the
namespace policy behind `scripts/check-extension-imports.py` is closed (every
`packages/*/src` import root is classified exactly once), the compat/negotiation/preflight
models carry no module paths or importable names (metadata-only shape), and the gate actually
rejects a violating fixture rather than passing vacuously.

- **Scope:** negative-path gate proof (a synthetic extension importing a product-private
  root is rejected; an unclassified new package root is rejected); structural assertion that
  the compatibility models expose no import surface.
- **Acceptance:** executed gate runs showing both the pass and the fail directions.
  Independent of slices 1–3.

### 5. `m9c-lifecycle-proof-compat-stages` — P2

Close the one integration seam found on this baseline: the end-to-end lifecycle proof
(`scripts/extension_lifecycle_proof.py`) proves the M9-B install lifecycle but has no M9-C
stages, so the epic's compatibility acceptance is currently provable only through
parametrized unit suites, not in the single lineage artifact CI publishes.

- **Scope:** add proof stages for deterministic re-resolution from a persisted lock, one
  required-dependency conflict and one cycle rejected before activation, and a preflight
  evaluation against a target contract; extend `lineage.json`/`lineage.md` accordingly.
- **Acceptance:** the extended proof runs green end-to-end (CI `formal-conformance` gate);
  the new stages fail loudly if resolution or preflight regress. Depends on slices 1–3
  (reuses their fixtures and expectations).

### 6. `m9c-epic-convergence` — P3

Consolidate per-bullet executed evidence from slices 1–5 into one epic-closeout record under
`docs/testing/`, reconcile any defect the earlier slices recorded, and confirm no child
closure claim was accepted without a current-baseline run.

- **Scope:** documentation of evidence plus any bounded repair the reconciliation surfaces;
  no new feature work.
- **Acceptance:** each of the epic's six acceptance bullets maps to a named executed run on
  the then-current baseline; epic is ready for acceptance review. Depends on slices 1–5.

## What this plan deliberately does not do

- It does not re-open or re-implement #955/#956/#957; their surfaces are landed and verified.
- It does not extend the epic's scope (no new authority, no second execution model); the
  canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` model and the M9 platform rules
  (#937) are constraints every slice inherits.
- It does not treat GitHub "closed" state on the children as acceptance proof — every slice
  re-proves its bullets on the baseline it lands against.
