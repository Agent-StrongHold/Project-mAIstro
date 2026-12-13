# ATTEMPT-RETRO — issue #2866 (pattern schema + BookMaker as importable data)

## What I tried
- Focused validation round at head `90caacc547` (implementation: `services/workspace_patterns.py` 1088 lines, `routes/patterns.py`, `data/patterns/bookmaker.json`, 34 tests, inventory note). No `check-*.log` files in the job directory, so I ran the whole battery myself instead of trusting prior retros.
- Branch had diverged from origin/develop by 1 commit (`48254f8d24`, #2869 M3-E packs — touches `maistro-design` packs + `test_design_packs_route.py`, zero overlap with our 7 files except `ATTEMPT-RETRO.md`). Merged origin/develop, resolved the retro conflict to this lane's version (same convention as 1d649e56f0), committed as `e14735f65d`.
- Re-synced venv (`uv sync --locked --extra dev`, no lock change) and re-ran everything at the merged head: 34/34 pattern tests; adjacent suites (module_registry/home_layouts/composition_runtime/home_routes, 162 passed); ruff check + format --check clean; `check_enumerations.py` (no new gaps), `check-route-permissions.py` (43 declared, none new), `check-suite-inventory.py` (21 suites match, both notes' deltas counted), `check-api-route-contracts.py` (364 handlers, 0 canned), `check-radon-baseline.py` (124==124), `check-conductor-permission-matrix.py` (OK), vulture CI-exact argv (exit 0).
- Independent live evidence through the real service module: import→export == canonical input bytes (1232 B); export→import→export identity; drift refusals (`PatternStateDrift` on unpin via `set_region_pinned_scope` and on region removal via `save_composition`); BookMaker refuses `UnknownPackage: canvas.studio` against the real registry; seed `story_template_yaml` sha256 `b885181b5b6c423e…` == POC YAML byte-for-byte.
- Full backend suite at merged head: 5458 passed / 125 skipped (7:33) — includes #2869's updated 12-pack pins.

## What worked
- The implementation held up under independent re-verification at a *new* head (merged #2869): every schema refusal, the authority-preserving import, byte-stable verified export, and all 9 focused gates stayed green with no ledger edits.
- Verify-then-merge order: checked file overlap before merging (only `ATTEMPT-RETRO.md` conflicted), so the sync was a one-file resolution, no code reconciliation.
- Live probes reproduce the tests' claims through the real authorities (registry, layout store, template store) — not fixtures.

## What didn't
- AC-4 (shell CSS tokens/geometry from #2859 + visual regression) remains unreachable: dispatch evidence (captured after last retro) shows PR #2859 open, draft=true, merged=false. Shell work is outside this lane.
- DoD end-to-end (import BookMaker → PDF → lossless re-import) stays sequenced behind #2863/#2864/#2865 (all open): BookMaker honestly refuses `UnknownPackage: canvas.studio` until they register their packages/widgets.
- First drift probe found no rows (wrong store key shape) — rewrote it with `CompositionScope` + the layout store's real API; the earlier probe's "DRIFT NOT REFUSED" was my probe's bug, not the service's.

## What might work next
- Land #2859, then derive shell tokens/geometry (AC-4) and visual regression with canonical state.
- When #2863/#2864/#2865 register `canvas.studio`/`catalog.books`/`commerce.fulfillment` with the widget ids in `bookmaker.json`, the HTTP import door works with no further code — verify import then goes green end-to-end.
- Move the seed's durable home from the import record into #2863's ProductTemplate store when it exists (running consensus in 3/3 retros).
