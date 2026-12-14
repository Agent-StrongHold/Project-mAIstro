# ATTEMPT-RETRO — #2884 verifier/writer round (L2884)

## What I tried
- Resolved the preserved develop-sync conflict first: the in-progress merge of `origin/develop` `5fe850ae09` had only `ATTEMPT-RETRO.md` conflicted (3-way: base = #2827 retro, ours = #2884 retro, theirs = #2888 decomposition retro). Resolved ours-primary + labeled historical appendix per the house precedent recorded at `81ecc50aea`; committed merge `2b01caff42`. `git diff --numstat origin/develop HEAD -- quality/` and vs `3c6ff1c6f7` both empty — no ledger rows touched by the merge.
- Read the authoritative issue body from dispatch-context.json: five checkbox acceptance criteria. All 53 issue comments are bot progress/retro boilerplate; no owner decisions amend scope. Job directory contains no `check-*.log` files (verified with ls).
- Read `scripts/check-stale-baselines.py` and all 19 tests for meaning, not vacuity: fail-closed ancestor/commit/path validation, drift across 6 states, digest check, empty-inventory refusal; `test_rerendered_fixture_passes_drift_check` documents by its own comment that a hand re-pin passes.
- Ran the battery at merged head: `uv sync --locked --extra dev`; `uv run pytest tests/test_check_stale_baselines.py tests/test_check_suite_inventory.py tests/test_m1_golden_baselines.py -x -q` → 116 passed; `uv run pytest tests/cross_product_parity/test_cross_product_parity.py -q` → 45 passed (merged #2883 oracle v2 green); `uv run ruff check .` → all checks passed; `uv run ruff format --check .` → 8019 files already formatted; `uv run python scripts/check-suite-inventory.py` (CI argv from ci.yml:787) → exit 0, 21 suites match, 41564 unique identities.
- Probed the gate against the production tree with uncommitted /tmp inventories: registering `tests/golden_baselines/manifest.json` pinned at its actual lock commit `48ec425421` with its real derivation paths → `ok: 1 artifact(s)`, exit 0; same artifact pinned at pre-merge `3c6ff1c6f7` → `FAIL: ... stale since 3c6ff1c6f7: tests/cross_product_parity/harness.py`, exit 1.

## What worked
- The develop sync resolved cleanly once diagnosed; the auto-merge had staged everything except the per-lane retro file, and the precedent made the resolution mechanical.
- AC-5 (self-check: deliberately stale fails, re-derived passes) is proven two ways: 19 CLI tests in real throwaway Git repos (within the 116 passed) and the two real-tree probes above.
- The merged tree is internally consistent: suite inventory gate exit 0, ruff clean, quality/ byte-identical to both parents, merged oracle v2 tests green (45 parity + m1 golden tests inside the 116).

## What didn't
- AC-1 UNMET: no production inventory exists — `grep -rln derived_from_commit` over JSON/YAML returns nothing outside scripts/tests.
- AC-2 UNMET: `grep -rn check-stale .github/` returns nothing; `scripts/check-stale-baselines.py:2-5` itself forbids required-CI wiring until the inventory and replayable capture adapters are reviewed.
- AC-3 UNMET: no capture tooling exists; the tests' own recapture is a documented hand re-pin, so hand-edited provenance is not detectable/refused yet.
- AC-4 UNMET: golden oracle v2, reachability baseline and egress classification list are registered nowhere; `quality/` untouched vs origin/develop.
- My first combined `grep -c ... && pytest` probe exited 1 because `grep -c` returns 1 on zero matches, short-circuiting pytest — caught by rerunning the suites individually (45 passed; the 116 run had already passed).

## What might work next
- Implement round (not verifier): build the production inventory by inventorying real consumers first (golden v2 capture scripts + observations, `quality/reachability-baseline.json`, the egress classification list in `scripts/check-model-egress.py`), with true derivation paths.
- Write capture adapters that write provenance (sha256 + derived_from_commit + derivation_paths) as a byproduct of a real capture run, so a hand edit is detectable by re-running the capture; only then register AC-4's first three artifacts from develop's trusted base.
- Wire `check-stale-baselines.py` into `.github/workflows/ci.yml` only after the inventory is real; the CLI already refuses empty inventories, so a fake-green no-op wiring is impossible but also pointless until registration exists.
