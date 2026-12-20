# ATTEMPT RETRO — lane L2985 (slice `semantic-exfiltration-detection`, epic #906) — repair round

## What I tried
- Resolved the in-progress develop-sync merge (`eebe672ba4` into branch): only `ATTEMPT-RETRO.md` conflicted; restored the lane's HEAD version (conflicted file backed up at `/tmp/ATTEMPT-RETRO.conflicted.bak`), committed the merge as `e28dbfd62f`.
- Job dir has **no `check-*.log` files** (manifest `"checks": []`): the verifier claim was unverifiable, so all acceptance validation was re-executed locally against reachable production code.
- Recovered the slice contract from the retired ledger (`git show 72cb96dd27^:docs/planning/epic-906-slices.md`, Slice 5): 4 ACs — corpus ≥5 exfil + ≥5 legit; rates with CIs; existing structures only / no new event authority; cost measured at 10–50 calls per Run.
- Validation run: `uv run pytest packages/maistro-core/tests/security/{warden,sentinel} -q` (324 passed, 1 skipped); measurement suite `-s`; `ruff check .` + `format --check .`; `check-vulture-baseline.py` with CI args; `check-reachability.py`; `check-doc-links.py`; `check-suite-inventory.py --suite packages/maistro-core/tests`; scoped mypy; merged-in `tests/test_m8_emerging_direction_dispositions.py` (15 passed).

## What worked
- The stuck gate is unstuck: `--suite packages/maistro-core/tests` collects **22579** = baseline 21404 + Σ non-README deltas 1175; without this change's +37 it would be 22542, so the delta in `docs/testing/inventory-notes/warden-sequence-scanner.md` is load-bearing and confirmed (README excluded per `scripts/check-suite-inventory.py:362-363`). Closes the follow-up in 3/3 prior retros.
- Measurement reproduced live: detection 18/19 = 0.947 (Wilson CI 0.754–0.991) vs 0/19 per-message baseline; FP 0/25 (CI 0.000–0.133); cost ratios 1.29×/0.82×/0.22× at 10/20/50 calls.
- All gates green: ruff (both), vulture CI-args exit 0 (1256 identities, no ledger edits), reachability exit 0, doc-links exit 0; tree clean at `e28dbfd62f` (ahead 5 of develop).

## What didn't
- Unscoped `check-suite-inventory.py` still trips on pre-existing collection errors elsewhere in the tree (brief documents ~34; suites need services/bare-python/PYTHONPATH per the script docs) — the scoped gate for the changed suite is the meaningful path and passes.
- mypy scoped to `packages/maistro-core/src`: 1 pre-existing `import-not-found` for `maistro_bootstrap.cli` in `cli/_install.py:20` — file untouched by this diff; the AGENTS.md typecheck command includes `packages/maistro-bootstrap/src`, absent from this venv.
- No scanner-behavior change: the measured 8-group miss (`spaced_key_characters`) stays pinned as a documented miss; consensus follow-ups (lower compaction threshold, two-char-run reading, staging composition root) are Warden/Sentinel-owner (ADR-073 GRADUATE-route) decisions, not slice ACs.

## What might work next
- Push the branch (blocked here: no GitHub mutations) so PR #3191 moves past `635e7b3635` to `e28dbfd62f`; integration approval is the supervisor's call.
- Warden/Sentinel owners: decide on lowering the compaction threshold or adding a two-character-run reading to close the 8-group miss; widen the corpus before any GRADUATE claim.
- If CI ever needs an unscoped inventory run, fix the ~34 pre-existing collection errors tree-wide first.
