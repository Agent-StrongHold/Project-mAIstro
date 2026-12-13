---
inventory-delta:
  packages/maistro-bootstrap/tests: +4
  tests/: +19
---

# #2824 bootstrap split inventory note

## What changed

- Added `scripts/check-bootstrap-boundary.py` which fails if any
  `maistro_bootstrap` install-wizard module imports `maistro_bootstrap.builders`,
  or if any builders module imports a non-builders `maistro_bootstrap` module.
  Handles absolute imports, parent-package submodule imports (e.g.
  `from maistro_bootstrap import builders`), and relative imports from both
  regular modules and `__init__.py`.
- Wired `python scripts/check-bootstrap-boundary.py` into
  `.github/workflows/ci.yml` (`test` job) next to `check-suite-inventory.py`
  and `check-test-duplicates.py`, making `@tool/check-bootstrap-boundary`
  reachable in CI and active on every PR/merge-group run.
- Marked `maistro_bootstrap.builders.*` as DEPRECATED/FROZEN with retirement
  target 2026-06-30 and "no new consumers" notice.
- Removed the only loop->install import (`responses_callable.py -> repo_root`)
  by inlining `_find_maistro_engine_root` / `_is_engine_root`; boundary check
  passes.
- Deprecated the `builders` optional extra **in place** in `maistro-bootstrap`'s
  pyproject (deprecation comment added; the extra is kept so existing
  `maistro-core[builders]` consumers still resolve — removal is deferred to loop
  deletion, per the #2824 consumer-migration step).
- Added 19 tests in `tests/test_check_bootstrap_boundary.py` (covering the live
  repo tree, absolute/alias/relative cross-boundary violations in both
  directions, `__init__.py` relative resolution, over-level relative imports,
  syntax error handling, and missing-package skip) and 4 unit tests in
  `packages/maistro-bootstrap/tests/test_responses_callable.py` (covering
  `_find_maistro_engine_root` and `_is_engine_root` for diff coverage).

## Test evidence (re-verified 2026-12-13)

- `uv run pytest packages/maistro-bootstrap/tests -q` => 278 passed, 5 skipped.
- `uv run pytest tests/test_check_bootstrap_boundary.py -q` => 19 passed.
- `uv run python scripts/check-bootstrap-boundary.py` => OK (12 install modules, 8 builders modules, no cross-imports).
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-bootstrap/tests --suite tests/` => pass.
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-ratchet-provenance.py` => pass (all ratchets green, `@tool/check-bootstrap-boundary` reachable).
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-reachability.py` => pass (75 unreachable = baseline).
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` => pass (1196/1196 reviewed, 0 unclassified).
- `uv run python scripts/check-diff-coverage.py <xml> --base origin/develop` => pass (all measured touched files >= 90% lines / 80% branches).
- `uv run ruff check .` and `uv run ruff format --check .` => clean.

## Acceptance mapping (honest)

- Package-boundary check: **DONE** (`scripts/check-bootstrap-boundary.py`,
  wired into `.github/workflows/ci.yml`, enforces both directions across
  absolute, parent-alias, and relative imports; proven by 19 tests in
  `tests/test_check_bootstrap_boundary.py`).
- SPEC-180 tests pass: **PARTIAL — wizard NOT relocated.** The SPEC-180 parity
  tests (test_plan/test_session/test_cli_answers et al.) pass, but against the
  wizard still living in `packages/maistro-bootstrap`; the "own package" move
  itself has not landed in this slice.
- Every former consumer has tracked migration / no longer imports loop: **NOT DONE**.
  Consumers still import `maistro_bootstrap.builders` (maistro-core builders TUI,
  maistro-rsi local_loop/contained_validation/__main__, maistro-evolve example).
  Migration requires the pack-driven lanes / governed one-shot seam (sibling
  lanes issue referenced by #2824) and is out of scope for a safe local change
  without that seam landing.
- Two model-egress ratchet entries removed or truthfully dispositioned: **NOT DONE
  as removal**. The raw HTTP model call still exists in `builders/responses_callable.py`
  (LiteLLMCallable). Removing the ratchet entry would be false while the code exists.
  Entries remain in `quality/model-egress.json`.
- Install wizard behavior unchanged: **DONE** (wizard modules untouched — empty
  diff vs the develop base for all non-builders `maistro_bootstrap` sources;
  SPEC-180 tests green).

## Residual / blocker

The issue's full acceptance requires relocating the wizard into its own package,
migrating/deleting the loop consumers, and removing the two model-egress entries.
Consumer migration depends on the sibling pack-driven lanes work and a governed
one-shot completion seam; doing it here would either break RSI/core consumers or
lie about the ratchet. This slice delivers the CI-enforced package boundary,
loop freeze/deprecation, and import decoupling.
