---
inventory-delta:
  - suite: packages/maistro-bootstrap/tests
    file: packages/maistro-bootstrap/tests/test_responses_callable.py
    added: 0
    removed: 0
    reason: "Adjusted monkeypatch target to match #2824 inlined repo-root helper (no install->loop import); test count unchanged."
  - suite: scripts
    file: scripts/check-bootstrap-boundary.py
    added: 0
    removed: 0
    reason: "New boundary gate script for #2824 (not a pytest suite)."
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
- Removed the unused `builders` optional extra from `maistro-bootstrap`'s
  pyproject (the loop remains in-tree but is no longer advertised as an install
  extra of the wizard package).

## Test evidence

- `uv run pytest packages/maistro-bootstrap/tests -q` => 273 passed, 5 skipped, 1 warning.
- `python3 scripts/check-bootstrap-boundary.py` => OK (12 install modules, 8 builders modules, no cross-imports).
- `uv run ruff check` on touched files => clean.

## Acceptance mapping (honest)

- Package-boundary check: **DONE** (`scripts/check-bootstrap-boundary.py`, executable).
- SPEC-180 tests pass: **DONE** (`packages/maistro-bootstrap/tests` full suite green).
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
- Install wizard behavior unchanged: **DONE** (wizard modules untouched except
  boundary-proofing; SPEC-180 tests green).

## Residual / blocker

The issue's full acceptance requires migrating/deleting the loop consumers and
removing the two model-egress entries. That depends on the sibling pack-driven
lanes work and a governed one-shot completion seam; doing it here would either
break RSI/core consumers or lie about the ratchet. This attempt delivers the
enforceable boundary + deprecation/freeze + import decoupling, and records the
remaining migration as blocking.
