# Attempt retrospective — lane L2832 (#2832 factory quality practice, CI repair)

## What I tried
- Preserved incoming uncommitted salvage (`../incoming-2832.patch`) from prior timed-out repair (`5814e4937ead`): 6 CLI/edge tests in `tests/test_check_package_boundaries.py` + `docs/testing/inventory-notes/2832-ci-repair-boundary-gate-cli.md`.
- Root-caused all 9 CI failures on `494abd483fad`: `workflow-lint` (missing ruleset/obligations wiring, fixed in `b74ddffb47`), `integration-scope` (downstream skip of `docker-build` because `workflow-lint` failed), `exact-debt-ledger` / `Quality / Reachability` / `Quality / Acceptance state` (`maistro.factory.promotion` unclassified unreachable leaf, fixed in `8d7942c18e`), `test` + `coverage (root gates tree)` (10 root gate tests from those two causes), `Coverage gate` (`scripts/check-package-boundaries.py` at 78.6% changed-line coverage), and `Quality gate` (downstream aggregation).
- Updated `docs/testing/inventory-notes/2832-ci-repair-boundary-gate-cli.md` delta from `tests/: +6` to `tests/: +8` (+6 CLI tests + +2 `test_ci_quality_split.py` cases from `b74ddffb47`) and committed (`cce4daad36`).
- Reverted `362cd26b07` (`d91cb9d6fe`) so `docs/testing/inventory/baseline.json` has zero diff vs `origin/develop` (`d1564fe1e2`) instead of a 1579-line shared-file compaction conflict magnet; verified mathematical equivalence across all 21 suites.

## What worked
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-ratchet-provenance.py` -> RC=0 (all 9 ratchets + 56 quality JSON consumers OK).
- `uv run python scripts/check-shipped-surface-truth.py` -> RC=0; `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` -> RC=0 (1196/1196 reviewed).
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-reachability.py` -> RC=0 (1616 modules, 75 unreachable); `scripts/check-reachability-dispositions.py` -> RC=0 (75/75).
- `uv run python scripts/check-package-boundaries.py` -> RC=0 (65 banked edges unchanged); `scripts/check-diff-coverage.py --base origin/develop` -> RC=0 (4 measured changed files >= 90% lines / 80% branches; `promotion.py` 100%/100%).
- Workflow-lint checks: `actionlint 1.7.7 -oneline -shellcheck`, `check-install-functions.py`, `check-required-checks.py` (84 checks), `check-uv-setup.py`, `check-workflow-write-safety.py`, `check-branch-protection.py`, `node --test tests/ci/integration-scope.test.cjs` (14/14), `shellcheck --severity=warning tools/*.sh install.sh get.sh` -> all RC=0.
- `scripts/check-suite-inventory.py --suite tests --suite packages/maistro-core/tests` -> RC=0 (`packages/maistro-core/tests: 20864`, `tests/: 7382`); `scripts/check-test-duplicates.py` -> RC=0 (0 duplicates).
- Targeted pytest: `factory/` (63), `factory_quality/` (12 in ~3.8s), and 7 root gate suites (`test_check_package_boundaries.py`, `test_check_branch_protection.py`, `test_check_reachability.py`, `test_check_required_checks.py`, `test_ci_quality_split.py`, `test_reachability_baseline_identity.py`, `test_check_suite_inventory.py`, 444 passed) -> all green.

## What didn't
- `scripts/check-ac-state.py --run-tests --ratchet --mandate d1564fe1e2` against a disposable `pgvector:pg18` container timed out locally at 300s (`Command timed out after 300 seconds`); static AC report matches all 8 static ceilings, and the exact failing `@pytest.mark.ac("SPEC-082926-f1c3/AC-3")` tests in `test_reachability_baseline_identity.py` now pass (39/39).
- `interrogate` is not installed in the `--extra dev` venv (`error: Failed to spawn: interrogate`).
- `uv run mypy --strict packages/maistro-core/src` hit 1 unrelated missing-import error on `cli/_install.py` (`maistro_bootstrap.cli`) because the worktree venv ran `--extra dev` instead of `--all-extras`; `mypy --strict packages/maistro-core/src/maistro/factory/` passed (8 source files, 0 issues).

## What might work next
- Re-run CI on the updated head; `workflow-lint` passing unblocks `docker-build` and `integration-scope`, and `Quality / Acceptance state`, `Quality / Reachability`, `exact-debt-ledger`, `test`, `coverage (root gates tree)`, `Coverage gate`, and `Quality gate` have all root causes fixed.
- Follow-up (out of #2832 scope): harden `react._execute_one_tool_call` for malformed provider `tool_calls` and widen `test_react_tool_call_fuzz.py`; decide whether `preferred` promotion also binds to design-pack lifecycle once pack-contract lands.
