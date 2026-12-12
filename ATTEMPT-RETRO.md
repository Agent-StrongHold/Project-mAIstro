# ATTEMPT RETRO — auto-2824 repair round (2026-12-12)

## What I tried
- Read the prior verify job's check logs (`/home/dev/maistro/jobs/46940c99…/check-4.log`): the only deterministic failure was `scripts/check-suite-inventory.py --suite packages/maistro-bootstrap/tests` → "cannot read `- suite: packages/maistro-bootstrap/tests` as `<suite>: <±count>`" (malformed `inventory-delta:` front matter in `docs/testing/inventory-notes/auto-2824-bootstrap-split.md`).
- Rewrote the note's front matter to the ledger grammar (`inventory-delta:` + `  packages/maistro-bootstrap/tests: +0`); removed the `scripts:` entry (`scripts` has no collection recipe and would fail `expected_counts()`); corrected false prose (the `builders` extra was deprecated in place, not removed; SPEC-180 marked PARTIAL since the wizard was not relocated; refreshed counts 274 passed/5 skipped).
- Ran the full battery: `uv run ruff check .` (pass), `uv run ruff format --check .` (7952 files formatted), `uv run pytest packages/maistro-bootstrap/tests -q` (274 passed, 5 skipped), the suite-inventory gate (ok: 279 = expected), `scripts/check-model-egress.py` (OK, 16 callers), `scripts/check-bootstrap-boundary.py` (OK: 12 install, 8 builders, no cross-imports).
- Negative-validated the boundary gate in /tmp with redirected ROOT/PKG: synthetic INSTALL→LOOP and LOOP→INSTALL imports both produce violations and `main()` exits 1; builders→builders and builders→maistro-core imports correctly allowed.
- Verified criterion 5 (wizard unchanged): empty diff for all non-builders `maistro_bootstrap` sources vs base 5eb65539; verified freeze: DEPRECATED markers with 2026-06-30 retirement target on all 8 builders modules; `builders` extra kept-with-deprecation so `maistro-core[builders]` consumers resolve.
- Grepped develop (`origin/develop` = base 5eb65539): no pack-driven lanes / governed one-shot seam exists yet — consumer migration (criterion 3) has no upstream seam to land on.

## What worked
- The suite-inventory ledger gate now passes: `ok: 1 suite(s) match the recorded inventory` (279 collected = baseline 234 + unfolded deltas).
- The boundary check is proven in both directions (negative harness above), satisfying criterion 1's enforceability.
- `--show` ledger-only mode parses all 1536 unfolded notes cleanly — my note no longer poisons the whole-gate parse.

## What didn't
- Criteria 2 (relocation), 3 (consumer migration/no imports), 4 (model-egress entries removed / no raw HTTP in retired path) remain unmet in the branch; `maistro-core/src/maistro/cli/_builders_tui.py:192-202`, `maistro-rsi/src/maistro_rsi/__main__.py:561`, `local_loop.py:815-816`, `maistro-evolve/examples/builders_swebench_live.py:36-38` still import `maistro_bootstrap.builders`, and `builders/responses_callable.py` still does raw gateway HTTP, so its `quality/model-egress.json` entry cannot be truthfully removed (the ratchet fails on a pruned entry whose caller still exists).
- `check-bootstrap-boundary.py` is not wired into any `.github/workflows/*.yml` job.

## What might work next
- Land the sibling lanes issue (pack-driven lanes + governed one-shot completion seam), then migrate core TUI, rsi local_loop/__main__/contained_validation, evolve example; delete `maistro_bootstrap/builders/`, drop the `builders` extra, prune the two model-egress entries, and remove `sensitive_paths.py`'s builders entries.
- Wire `scripts/check-bootstrap-boundary.py` into ci.yml next to the other `check-*.py` gates.
- Perform the wizard relocation into a dedicated package (e.g. `packages/maistro-install`) with SPEC-180 parity tests moved/kept green — that is criterion 2's remaining half.
