# ATTEMPT-RETRO — #2830 Codex-P1 repair round (job ea5984db, salvage of uncommitted work)

## What I tried
- Backed up the uncommitted salvage (`git diff > jobs/…/salvage/incoming-2830-uncommitted.patch`): a partial fix for Codex P1 `pack_proposal.py:749` (line endings in the diff applier) and `:1615` (recovery clobbering newer commits).
- Reproduced both on HEAD's code with HEAD's module loaded side-by-side: `ValueError: diff context does not match base manifest` for pretty-printed manifests and for a `\ No newline` diff.
- Probed the salvage's applier: wrong on git-style "base lacks final newline -> candidate gains one" (dropped the `\n`); ruff F841/E741×2/C901; would not format.
- Reworked `pack_proposal.py`: `_line_ending`/`_dominant_eol`/`_context_matches`/`_terminate_final_line`/`_hunk_index`; non-final hunk lines normalize to the base's dominant EOL; final line: marker wins, else own terminator kept (git semantics), else inherit the base line's ending; `@@ -0,0` insertion at top accepted.
- Reworked recovery: `_live_sha256`, `_committed_candidate_owner` (journal = ownership registry), `_settle_interrupted_entry` under the per-target lock, newest-first undo, `RecoveryReport.skipped_foreign_targets`, `recovery_skipped` audit outcome; CLI prints the new field.
- Reconciled the salvage's "commit landed -> leave candidate bytes" with the module contract ("recovery cleanly rolls back"): a landed commit is rolled back so journal stage, audit outcome and live target agree.
- Made the test helper `_diff_between` emit `git diff`'s `\ No newline at end of file` markers (the canonical producer is `git diff`; no in-repo difflib producer exists).
- Tests: +15 node IDs (11 applier, 4 recovery). Inventory note delta 32 -> 47.

## What worked
- Regression proof: HEAD file swapped in (saved copy + trap-restore) -> `15 failed, 30 deselected`; restored -> `45 passed`. (PYTHONPATH shadowing does NOT work here: pyproject `pythonpath` wins — the first "15 passed" was a false proof.)
- `uv run pytest packages/maistro-rsi/tests -q` -> `1949 passed, 4 skipped` (before the +15 were added; test file alone 45 passed after).
- CI-exact mypy (10 src dirs) -> `Success: no issues found in 1214 source files`.
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` -> exit 0, `1196 reviewed identities -> 1196 findings` (no ledger amendment needed).
- `ruff check .` / `ruff format --check .` -> clean (7959 files). `check-model-egress.py` -> exit 0 (46 direct-effect sites dispositioned). `check-suite-inventory.py` -> exit 0, `ok packages/maistro-rsi/tests: 1953`.

## What didn't
- Salvage as found: `ruff check` -> `C901 _apply_hunks_to_lines is too complex (13 > 10)`, `F841 last_hunk`, `E741 l`; `git-candidate-gains-final-newline` probe gave `'line1\nline2\nline3'` (candidate ends with `\n`).
- Salvage's recovery fix did not cover Codex's named scenario (B applied after A interrupted): live sha matched neither A's candidate nor pre_apply -> still restored A's backup over B.
- `mergeable_state: dirty` on PR #2842 (dispatch capture): develop moved to 767380463 while the branch last synced d1564fe1e2. Not merged this round (time budget) — no conflict resolution attempted.
- Owner walkthrough with a real operator-recorded activation contract file remains outstanding (4th retro in a row); not manufacturable locally.

## What might work next
- Develop sync: `git fetch origin && git merge origin/develop` in this worktree, resolve in place, re-run the gates above (especially vulture + inventory: `quality/*.json` merge cleanly while losing rows — compare row counts vs `origin/develop` after).
- Re-enqueue PR #2842; `test` and `lint-and-type-check` were green locally at f3b4e8fcb3 and the only merge-queue blocker recorded was a `gh` rate limit (HTTP 403), not a check failure.
- Owner walkthrough for the "Evidence required" line; then a follow-up guard test that `import maistro_rsi` never pulls `maistro.tools.*` at import time (fastmcp).
- Residual: an operator hand-edit (no journal entry) made between an interruption and recovery is indistinguishable from corruption and is still restored from backup (pinned by `test_recovers_corrupted_target_and_new_target_partial_writes`); an mtime guard would change that pinned semantics.
