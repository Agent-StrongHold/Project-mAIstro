# ATTEMPT-RETRO — #2830 salvage round (job 18910eda28c3)

## What I tried
- Salvaged the uncommitted diff found at start (pack_proposal.py + test_pack_proposal.py): diff-fidelity guard, decision→bytes binding + stale-target guard, cost-per-decision population fix.
- Ran the validation battery; repaired actual gate failures: I001 imports (x3), F841 unused var, W291/format drift, C901 complexity 14>10 in `_apply_unified_diff` (split into `_iter_diff_body`/`_parse_unified_diff_hunks`/`_apply_hunks_to_lines`).
- Added 4 missing meaningful tests: partial cost coverage → None (not diluted), decision→bytes digest binding (real proposal_id reuse), record-subject binding (tampered record via `dataclasses.replace`), CLI dispatcher fail-closed on unhandled parsed command (fixes cli.py:339 partial branch arc flagged by diff-coverage).
- Mutation proofs via /tmp scripts: guard disabled → stale diff accepted; old `_compute_cost_per_decision` restored → diluted 0.25; binding check excised → wrong bytes installed.
- Updated `docs/testing/inventory-notes/2830-rsi-pack-proposal-rework.md` (+24 → +32, truthful per-class counts).

## What worked
- Full rsi suite: 1934 passed, 4 skipped (~3.5 min). `uv run ruff check .` / `ruff format --check .` clean (7953 files).
- Gates with CI args: `check-model-egress.py` OK; `check-suite-inventory.py` OK (21 suites, 41126 node IDs); `check-radon-baseline.py` OK; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` OK (1196 identities); `check-diff-coverage.py --base b51b303cf…` OK after the cli.py arc fix.
- All five ACs mapped to production code + tests (see MAISTRO_RESULT acceptance).

## What didn't
- No `check-*.log` files existed in the job dir — the driver died on provider 429/400 before running any checks; all validation here was run by me.
- First CLI unknown-command test failed as written: argparse `choices` rejects bogus names before dispatch (`invalid choice: 'nonsense-command'`); the dispatcher's `parser.error` arc is only reachable via a hand-crafted parsed namespace (defense-in-depth test).
- `maistro_rsi` not importable via bare `uv run python` (only pytest pythonpath) — mutation proofs needed explicit sys.path setup.

## What might work next
- Owner walkthrough of `recover-proposals` + promotion gate with a REAL operator-recorded activation contract file (3/3 retros concur; synthetic + schema-parity tests cover mechanics only).
- Retire `local_loop.py` + `maistro_bootstrap.builders` callers onto pack_proposal in a dedicated PR (3/3 retros concur; zero overlap with this branch's diff).
- Consensus: branch is safe to merge after owner walkthrough; no develop-sync conflicts (5eb6553 already merged into HEAD 3bd25e6).
