---
inventory-delta:
  packages/maistro-bootstrap/tests: +0
---

# #2824 bootstrap split inventory note

## What changed

- Added `scripts/check-bootstrap-boundary.py` which fails if any
  `maistro_bootstrap` install-wizard module imports `maistro_bootstrap.builders`,
  or if any builders module imports a non-builders `maistro_bootstrap` module.
- Marked `maistro_bootstrap.builders.*` as DEPRECATED/FROZEN with retirement
  target 2026-06-30 and "no new consumers" notice.
- Removed the only loop->install import (`responses_callable.py -> repo_root`)
  by inlining the tiny root-finder; boundary check now passes.
- Deprecated the `builders` optional extra **in place** in `maistro-bootstrap`'s
  pyproject (deprecation comment added; the extra is kept so existing
  `maistro-core[builders]` consumers still resolve — removal is deferred to loop
  deletion, per the #2824 consumer-migration step).

## Test evidence (re-verified 2026-12-12)

- `uv run pytest packages/maistro-bootstrap/tests -q` => 274 passed, 5 skipped, 1 warning.
- `uv run python scripts/check-bootstrap-boundary.py` => OK (12 install modules, 8 builders modules, no cross-imports).
- `uv run ruff check .` and `uv run ruff format --check .` => clean.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-bootstrap/tests` => pass (see below).
- No suite count moved: the only test edit adjusted a monkeypatch target to the
  inlined `_find_maistro_engine_root` helper, so the delta block above records `+0`.

## Acceptance mapping (honest)

- Package-boundary check: **DONE** (`scripts/check-bootstrap-boundary.py`, executable, both directions enforced; not yet wired into CI).
- SPEC-180 tests pass: **PARTIAL — wizard NOT relocated.** The SPEC-180 parity
  tests (test_plan/test_session/test_cli_answers et al.) pass, but against the
  wizard still living in `packages/maistro-bootstrap`; the "own package" move
  itself has not landed in this attempt.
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

The issue's full acceptance requires migrating/deleting the loop consumers and
removing the two model-egress entries. That depends on the sibling pack-driven
lanes work and a governed one-shot completion seam; doing it here would either
break RSI/core consumers or lie about the ratchet. This attempt delivers the
enforceable boundary + deprecation/freeze + import decoupling, and records the
remaining migration as blocking.
