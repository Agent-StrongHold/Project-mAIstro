# ATTEMPT RETRO — auto-2824 CI-repair round (2026-12-13)

## What I tried
- Backed up prior uncommitted diff (`../incoming-2824.patch`) and finished the in-progress merge of `origin/develop` (`b51b303cfa`), resolving the `ATTEMPT-RETRO.md` conflict cleanly (`d75226c896`).
- Reproduced all 7 CI failures locally: `check-ratchet-provenance.py` (`exact-debt-ledger`), `check-reachability.py`, 4 root reachability tests (3 `@pytest.mark.ac` tests explaining `Quality / Acceptance state`), and `check-diff-coverage.py` (`responses_callable.py` 10% of 30 changed lines; `scripts/check-bootstrap-boundary.py` unmeasured).
- Wired `python scripts/check-bootstrap-boundary.py` into `.github/workflows/ci.yml` (`test` job, next to `check-test-duplicates.py`), rooting `@tool/check-bootstrap-boundary` in the reachability graph without ledger edits.
- Completed the Codex P2 fix in `scripts/check-bootstrap-boundary.py`: resolved relative imports via `_package_parts(path)` (accurate for both `__init__.py` and regular modules), guarded over-level relative imports, checked imported submodule aliases, and extracted `_resolve_import_from` to satisfy ruff `C901`.
- Added 19 unit tests in `tests/test_check_bootstrap_boundary.py` and 4 unit tests in `packages/maistro-bootstrap/tests/test_responses_callable.py` (covering `_find_maistro_engine_root` / `_is_engine_root`).
- Updated `docs/testing/inventory-notes/auto-2824-bootstrap-split.md` (`packages/maistro-bootstrap/tests: +4`, `tests/: +19`).

## What worked
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-ratchet-provenance.py` -> OK (56 quality JSON consumers, all ratchets green including reachability 75->75).
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` -> OK (1196/1196 reviewed, 0 unclassified).
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-reachability.py` and `check-reachability-dispositions.py` -> OK (75 unreachable = baseline).
- `uv run pytest tests/test_check_bootstrap_boundary.py tests/test_check_reachability.py tests/test_reachability_baseline_identity.py tests/test_check_required_checks.py tests/test_unit_suite_execution_partition.py tests/test_ci_vulture_ownership.py tests/test_check_gates_ran.py -q` -> 295 passed (all 4 previously failing reachability tests + 19 new boundary tests green).
- `uv run pytest packages/maistro-bootstrap/tests -q` -> 278 passed, 5 skipped.
- Combined coverage (`packages/maistro-bootstrap/src/maistro_bootstrap` + `scripts`) passed `scripts/check-diff-coverage.py --base origin/develop` (`ok: every measured file this change touches is at or above 90% lines / 80% branch arcs`; `check-bootstrap-boundary.py` 97% total, `responses_callable.py` 100% of changed lines).
- `scripts/check-suite-inventory.py --suite packages/maistro-bootstrap/tests --suite tests/` -> ok (`283`, `7376`); `check-test-duplicates.py`, `check-workflow-inventory.py`, `check-doc-links.py`, `check-model-egress.py`, `check-bootstrap-boundary.py`, `ruff check .`, `ruff format --check .` all green.

## What didn't
- Full issue #2824 closure remains incomplete: criterion 2 (wizard relocation to its own package) is not performed in this slice, and criteria 3 (consumer migration off `maistro_bootstrap.builders`) and 4 (removal of `quality/model-egress.json` entries / raw HTTP in `builders/`) remain blocked on the sibling pack-driven lanes issue + governed one-shot completion seam.
- `uv run mypy packages/maistro-bootstrap/src` reports 10 pre-existing errors (`import-untyped` on `maistro.*` and `no-any-return` at `container_sandbox.py:335`, `responses_callable.py:183`); zero errors in lines touched by this branch.

## What might work next
- Re-run hosted CI on PR #2836 to confirm all 7 previously failed checks (`exact-debt-ledger`, `Quality / Reachability`, `test`, `coverage (root gates tree)`, `Quality / Acceptance state`, `Quality gate`, `Coverage gate`) pass on this slice-1 boundary + freeze PR.
- Follow up in slice 2: relocate the install wizard into its own package (`packages/maistro-install`) with SPEC-180 parity tests green.
- After the sibling pack-driven lanes issue lands, migrate consumers (`maistro-core`, `maistro-rsi`, `maistro-evolve`), delete `maistro_bootstrap/builders/`, drop the `builders` extra, and prune the two `quality/model-egress.json` entries.
