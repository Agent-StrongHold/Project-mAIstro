## What I tried
- Read #2824 dispatch context, issue body, ADR/SPEC refs (SPEC-180, ADR-033), bootstrap package layout, consumer imports, and model-egress gate.
- Mapped consumers of `maistro_bootstrap.builders`: maistro-core builders TUI, maistro-rsi `local_loop`/`contained_validation`/`__main__`/competitors, maistro-evolve example/fixer_genome, and their tests; confirmed install-wizard modules had no builders imports.
- Added `scripts/check-bootstrap-boundary.py` (AST import scan) that fails on install->loop or loop->install cross-imports.
- Fixed the one boundary violation: `builders/responses_callable.py` imported `maistro_bootstrap.repo_root.find_maistro_engine_root`; inlined a small local helper (marked #2824/deprecated) so the loop no longer depends on install-wizard modules.
- Marked all `maistro_bootstrap.builders.*` modules as DEPRECATED/FROZEN (retirement target 2026-06-30, no new consumers) and annotated the bootstrap `builders` extra as deprecated.
- Updated `packages/maistro-bootstrap/tests/test_responses_callable.py` monkeypatch target to the inlined helper (behavior under test unchanged). Added `docs/testing/inventory-notes/auto-2824-bootstrap-split.md`.

## What worked
- `python3 scripts/check-bootstrap-boundary.py` => `bootstrap boundary OK: 12 install modules, 8 builders modules, no cross-imports.`
- `uv run pytest packages/maistro-bootstrap/tests -q` => `273 passed, 5 skipped, 1 warning in 25.32s` (SPEC-180/bootstrap suite green).
- `uv run pytest packages/maistro-bootstrap/tests/test_responses_callable.py -q` => `10 passed, 1 warning`.
- `uv run ruff check ...` / `uv run ruff format --check ...` on touched files => clean.

## What didn't
- Full issue acceptance not met. Consumer migration/deletion not done: maistro-core/rsi/evolve still import `maistro_bootstrap.builders` and need the sibling pack-driven lanes / governed one-shot completion seam (#2824 references "sibling lanes issue"); migrating without that seam would break consumers or fabricate a replacement.
- Model-egress entries (`maistro_bootstrap.builders.model_selector`, `maistro_bootstrap.builders.responses_callable`) not removed from `quality/model-egress.json` because raw model HTTP still exists in `responses_callable.py` (LiteLLMCallable). Removing entries would be dishonest; schema has no disposition field.
- Did not create a separate `maistro-builders` package / physically relocate loop out of bootstrap (would require consumer migration + dep/lock updates across packages). Boundary is enforced instead.

## What might work next
- Land the sibling pack-driven lanes / governed one-shot completion seam, then migrate `maistro-core` builders TUI, `maistro-rsi` local_loop/contained_validation/__main__/competitors, and `maistro-evolve` example/fixer_genome off `maistro_bootstrap.builders` one consumer at a time with tests.
- After consumers are migrated, delete `maistro_bootstrap/builders/`, remove the deprecated `builders` extra, and prune the two model-egress entries (or record truthful disposition) with the ratchet-provenance authorization flow.
- Wire `scripts/check-bootstrap-boundary.py` into CI (and optionally add a "no new imports of maistro_bootstrap.builders outside approved legacy consumers" check) once migration starts.
