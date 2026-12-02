# REPAIR NOTES — #1605 round 2 (NEEDS-DEEP-REVIEW resolution)

Job `0964652309f44b6689519dcb5a46f0ca`, lane L1605, worktree `/home/dev/Git/wt/auto-1605`.
Prior round: `acc61022e7ea431fa7ab5a69e393a011` committed `ebd068dba` and returned
NEEDS-DEEP-REVIEW with four findings. This round resolves each against evidence.

## Finding 1 — develop sync (behind 1)

`origin/develop` advanced by `091f4604e` (owner decisions D1–D9, touches only
`docs/ui/ui-options-catalog-20261130.md` — disjoint from this change's 10 files).
Merged conflict-free: merge commit `c7821d57e` = `ebd068dba` + `091f4604e`.
Quality ledgers verified intact post-merge (`git diff --numstat origin/develop -- quality/`
→ empty; inventory baseline untouched).

## Finding 2 — AC-9 live half UNVERIFIED

Re-confirmed unresolvable in this environment: no GitHub Actions access and push is
prohibited, so live PR/merge-group runner-minute numbers cannot be produced here.
`docs/ci/CI-EFFICIENCY-AUDIT-2026-09-26.md` §"Measurement report (AC-9)" contains:
4 historical observations (issue asks ≥3 *where available*), an explicit sample-limits
paragraph (single-runner hosted Ubuntu, 2026-09→2026-11, #104 variance, no separable
merge-group data), a compute **projection explicitly labeled as projection**, and
live evidence marked **PENDING** with the rule that no compute/throughput saving may
be claimed until the first landed run measures it. Negative producer/artifact fixtures
exist as executed tests (14 `test_verify_refuses_*` matrix + evaluator tests).
This is the honest ceiling; the live half requires an owner-side landed Actions run.

## Finding 3 — AC-6 scope fixtures

`quality.yml`'s `on:` block is untouched by the change (diff shows only the
`COVERAGE_EVIDENCE_BASE` expression added inside a step env). Scope behavior is
pinned by pre-existing suites: `test_gates_ran_merge_group_scope.py`,
`test_gates_ran_publisher_contract.py`, `test_branch_policy.py` — all pass.

## Finding 4 — full suite-inventory sweep

Re-ran the full sweep: collection errors are confined to
`extensions/reference-gallery/packages/gallery-renderer-pack` (1 error) and
`packages/maistro-ext-harness/tests` (9 errors) — both paths are outside this
change's 10-file allowlist (verified via `git diff --name-only`), i.e. pre-existing
and service/dependency-bound, not inventory drift ("broken suite, not inventory
drift" per the gate). `--suite tests/` (the only inventory-affected suite): ok,
1 suite matches the recorded inventory (+40 additions only, note
`docs/testing/inventory-notes/1605-coverage-execution-topology.md` unchanged this round).

## Validation executed this round (all on post-merge HEAD `c7821d57e`)

- `uv run pytest tests/test_coverage_execution_topology.py tests/test_ci_quality_split.py -q` → **136 passed**
- `uv run pytest tests/test_check_gates_ran.py tests/test_gates_ran_merge_group_scope.py tests/test_gates_ran_publisher_contract.py tests/test_check_required_checks.py tests/test_check_diff_coverage.py -q` → **187 passed**
- `uv run pytest tests/test_branch_policy.py tests/test_gates_ran_merge_group_scope.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` → **152 passed**
- `uv run ruff check .` → clean; `uv run ruff format --check .` → clean (7558 files)
- Gates (CI's exact arguments): `check-required-checks.py` ok (83), `check-branch-protection.py` ok (21/35, live read-back agrees), `check-workflow-write-safety.py` ok (34), `check-uv-setup.py` ok (79), `check-workflow-inventory.py` clean (34), `check-doc-links.py` ok, `check-compliance.py` ok, `check-adr-index.py` ok
- CI-parity lint: actionlint **1.7.7** + shellcheck **0.10.0** (`actionlint -shellcheck`) → exit 0; `shellcheck --severity=warning tools/*.sh install.sh get.sh` → exit 0

## Residual (owner-side)

Land the branch, then replace the audit doc's PENDING projection with the first
landed run's measured PR/merge-group numbers (the doc says so explicitly).

## Round 3 (job `8fd38b42ed694c3e900ed3acb2420bc9`) — complete dispatch context, fresh-develop sync

- **Previous block resolved:** the re-dispatch captured the full context
  (`complete_for_scope: true`, 87 sources incl. `issues/1609`), so the round-2
  "dispatch context incomplete; unable to collect issues/1609" blocker no
  longer applies. No new code findings arrived with it.
- **Develop sync:** `origin/develop` advanced 4 commits past the round-2 merge
  base (`091f4604e` → `656ef384e`: #2621/#2622/#2623/#2624 recert docs + one
  canvas PG test). Zero file overlap with this change's allowlist; merged
  conflict-free as `e245df391`. `git diff --numstat origin/develop -- quality/`
  → empty (ledgers intact).
- **Re-validation at `e245df391`:** topology suite 40 passed; related CI
  contract suites (`ci_quality_split`, `gates_ran` ×3, `branch_policy`,
  `required_checks`, `diff_coverage`, `workflow_inventory`,
  `workflow_write_safety`) 367 passed. Gates with CI's exact arguments:
  `check-required-checks.py` ok (83), `check-uv-setup.py` ok (79),
  `check-workflow-write-safety.py` ok (34), `check-branch-protection.py` ok
  (21/35), `check-workflow-inventory.py` clean, `check-doc-links.py` ok,
  `check-compliance.py` ok. `ruff check .` + `ruff format --check .` clean.
- **Suite inventory:** `check-suite-inventory.py` reports `tests/: 7077`
  (= develop's 7037 + the note's +40, accepted); its overall failure is 6
  pre-existing collection errors (extension suites + `maistro-ext-harness`,
  extension modules not installed in this venv) verified byte-identical on a
  detached `origin/develop` checkout — not drift from this branch. (Round 2's
  note undercounted them as 2; the substance — outside the allowlist, failing
  on develop too — is unchanged.)
- **Independent negative-path evidence (this round, not just the tests):**
  drove `scripts/coverage-evidence.py` stamp/verify against real fixtures:
  wrong candidate, stale attempt, tampered stamp, missing stamp, empty
  `.coverage`, unexpected artifact dir, sources outside `MEASURED_ROOTS`, and
  ambiguous re-stamp all exit 1 with named findings; happy path exits 0.
  Drove `scripts/check_ci_job_results.py` with cancelled / skipped / missing
  producer payloads → exit 1; complete-success payload → exit 0.
- **Inventory note:** fixed the stale post-round-1 test count (39 → 40, with
  the round-2 addition named); delta `tests/: +40` unchanged.
- **AC-9 live half:** still PENDING by necessity — no Actions access, push
  prohibited. Unchanged from round 2's finding.
