# ATTEMPT-RETRO — lane L2810 (issue #2810, graduate a latching hands-free native audio mode)

## What I tried
- Scoped the repair to #2810 at `d4f4ff06a266`, inspected the issue criteria, proposed ADR-121226-9f2e, transport implementation and supplied `check-0.log` through `check-4.log`.
- Ran the assigned vulture exact-identity command, both repository Ruff gates, the backend voice-session and CSP tests, and the Node voice transport tests. Changed only this retrospective.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: 1256 reviewed identities matched 1256 findings; no ledger amendment warranted.
- `uv run ruff check .` and `uv run ruff format --check .` passed. `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q`: 68 passed. `node --test packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs`: 7 passed. Driver suite inventory matched 5849 backend tests.

## What didn't
- `voiceLiveTransport.ts:265-266` forwards finalized text; lines 22–30 describe suppressing unsolicited provider replies and reading back canonical output. Passing transport tests do not demonstrate native provider turn semantics or equivalent authorized artifacts on real tasks.
- ADR-121226-9f2e:116–119: “Real-provider walkthrough still required”, “Paired device/browser scenario reports not yet collected”, “Real-browser audio-privacy verification still required”, and “Owner ratification outstanding”. No real audio session or owner walkthrough was run here.
- Dispatch named Gate C `in_progress`, not a failed install step; hosted completion on this SHA was not verified. Did not run destructive clean-install teardown against the shared Docker host.

## What might work next
- Have the owner resolve the native duplex/read-back distinction, then demonstrate two consented hands-free turns, interruption, mode switches, matching authorized artifacts and explicit end against a registered provider.
- Collect paired task/device/browser reports and wire-level mute/end, background, revocation, and late-completion evidence. Review graduation against #2809 before changing defaults. Verify Gate C on the candidate SHA in a disposable runner.

## Historical appendix — retro from origin/develop 21a8223a9c (lane L2830, RSI pack-proposal rework, job f140acd9eff64544899572773dbb308f)
## What I tried
- Found the lane mid-merge: an interrupted `git merge` of 204e5e01d3 with 3 unmerged paths. Resolved in place: ATTEMPT-RETRO.md (lane retro primary, develop retros as labeled appendices), `packages/maistro-rsi/tests/test_gateway.py` (union: kept our reasoning-split test AND develop's mutation-contract test, adapting only its transport seam to the governed `execute_model_chat`/`shared_client` path), `quality/direct-effect-call-sites.json` (regenerated via `check_direct_effects.py --update`; rebuilt from stages 2/3 first because the working-tree copy was partially hand-edited). Committed as bbadafce05.
- Merged origin/develop eebe672ba4 on top (only ATTEMPT-RETRO.md conflicted; L2966 retro appended). Committed as 1dbf4ea861.
- Verified the quality-ledger multiset warning: vulture rows identical to develop (13/13, multiset compare); direct-effects −3 rows are exactly the eliminated maistro-rsi raw-HTTP rows; model-egress diff is our 3 rsi module removals + develop's builder moves.
- Ran the full battery: ruff check/format, CI-exact mypy, maistro-rsi, root tests/, hive backend, exact-debt-ledger trio (CI argv), model-egress, direct-effects, suite-inventory, merge-markers, doc-links, cross-package-imports.
- Root tests/ caught a real staleness: `capture_baseline_provenance` — merged tree has 1694 production modules (our `pack_proposal.py`) vs recorded 1693; re-derived via `scripts/capture-baseline-provenance.py --mode capture` (committed a0403783e1).

## What worked
- develop's mutation-contract tests caught a REAL regression our rewrite introduced: `gateway.py` read `completion_tokens` from `completion_tokens_details` instead of top-level `usage`, so `gateway_token_split` logged `output_tokens=-3` for reasoning=3/completion=10. Fixed in `packages/maistro-rsi/src/maistro_rsi/gateway.py` (one line); all 6 gateway tests now pass.
- Same for `test_free_router.py::test_free_router_mutation_contracts`: only the seam (`fr._post` → `fr._run_model_chat`) needed adapting; every mutant-killing assertion preserved. 24/24 pass.
- Merge-interaction audit via `comm` of the two per-side diffs: both-sides-changed files were only ATTEMPT-RETRO.md, test_gateway.py, test_free_router.py, test_intervention.py (clean union — full rsi suite green), and the two quality ledgers.
- Final green: ruff check + format clean; CI-exact mypy `Success: no issues found in 1279 source files`; maistro-rsi `2010 passed, 4 skipped`; root tests/ `7486 passed, 146 skipped`; hive backend `5682 passed, 126 skipped`; vulture `1256 reviewed -> 1256 findings` exit 0; ratchet-provenance/shipped-surface-truth exit 0; direct-effects 42 sites all dispositioned; model-egress OK; suite-inventory 21 suites match; no conflict markers; doc links resolve; cross-package imports ok.

## What didn't
- The prior attempts died mid-merge (rate limit / worker error), leaving 3 unresolved paths and a hand-edited ledger copy — the working-tree `quality/direct-effect-call-sites.json` did not match either merge stage, so it had to be rebuilt from `:2:`/`:3:` before `--update` could run.
- AC1 (raw model HTTP) needed more than the ledger: the remaining `client.post` in `free_router.py` is OpenRouter admin/credential discovery (`_post`/`_get` via guarded `sync_client`), not model chat — documented here so no future round mistakes it for a violation.

## What might work next
- Re-enqueue PR #2842: merge-base with origin/develop is now eebe672ba4 (develop tip), tree clean at a0403783e1 + the retro commit; all locally-runnable gates are green. Remaining unproven locally as before: docker-build / hive-conductor-e2e / wheel-imports (integration-scope) and the hive frontend npm lint/build (branch carries zero frontend diffs; develop's own CI covers them).
- Owner walkthrough for the issue's "Evidence required" line (real operator-recorded activation contract) remains outstanding — 5th retro in a row; not manufacturable locally.
- Residual (unchanged): an operator hand-edit with no journal entry between an interruption and recovery is indistinguishable from corruption (pinned by `test_recovers_corrupted_target_and_new_target_partial_writes`); pack proposal sources stay deterministic proxies until the pack-contract issue lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout.

## Historical appendix — retro from origin/develop 204e5e01d3 (lane L3115, epic #3115 decomposition deliverable, job 773b50dc6c01400b99f3a65ad64ae641)
- Inspected job dir with no check-*.log files (prior attempt died on a gemini provider 400); parsed dispatch-context.json (37 sources).
- Wrote `docs/planning/epic-3115-slices.md` + `.json` (5 slices) only; no product code. check-doc-links.py clean.
- Grounded slices in `canonical_store.py` (list_hitl_due, `_CANDIDATE_PAGES`, `TERMINAL_SETTLE_QUIET_PERIOD`), fair_scan/continuation/recovery/attempt_executor, ADR-081226-7248.

## Historical appendix — retro from origin/develop eebe672ba4 (lane L2966, issue #2966 slice m8-emerging-directions-disposition)
- Drove M8-G..M8-M emerging-direction families to terminal dispositions (#2966); docs(research) commit landed on develop as eebe672ba4.

## Historical appendix — retro from origin/develop 69a7e60ba3 (lane L2704 repair, job a0910be8f33a4260ba87a053e42a1747)

## What I tried
- Diagnosed the preserved block: an interrupted develop-sync merge of the epic-22 lane commit (444e6f4a5d) sat mid-conflict on the shared retrospective file; the prior gitleaks repair (ddd2fe9313, fingerprint for commit 1fbb7d28d3) was already committed.
- Resolved the retrospective conflict to this lane's version, completed the merge, then merged origin/develop tip 321354779f (declared base, #2785) — the second merge re-conflicted on the same shared retro file and was resolved the same way (git-show redirect, no restore/clean).
- Re-ran the driver battery plus gates with CI's exact arguments: ruff check and format, the gitleaks PR-range arm (321354779f..HEAD), the protected-branch full-history arm, the M7 commercial-boundary fitness suite (6 passed), doc-links, adr-index, backlog consistency (167 items), the vulture ledger with the CI scan arguments (1196 identities exact), and suite inventory (21 suites).
- Verified the branch's net diff vs develop is exactly three non-code files (ignore entry, shared retro, epic-2704 decision-gate table) and that product code is byte-identical to the measured head 98ed831603, so the table's AST counts stay valid.

## What worked
- Both sync merges completed; tree clean; origin/develop tip is now an ancestor of HEAD (364ff7309b).
- PR-range gitleaks arm: "no leaks found", exit 0 — the named SAST / Gitleaks failure is repaired; the bandit/semgrep aggregator has zero Python delta vs develop to scan.
- Fitness suite 6 passed at the synced head; all five check scripts exited 0.

## What didn't
- The full-history (--all) arm reports 3 leaks from commits 97e31c6268 and 6b7877a8f7 — but both are confined to the unmerged auto-1143 and m1-1176-b1 lane branches (not reachable from HEAD or develop; files at HEAD are clean). This is the rebase SHA-drift the ignore file's own header documents; the dispositions belong to those lanes, not this PR's range.
- D1–D4 decision ratification and native GitHub hierarchy reconciliation remain owner actions outside worker authority, so epic #2704 stays open at the epic level.

## What might work next
- Supervisor: re-run CI on the repaired head to confirm SAST / Gitleaks and the SAST aggregator go green; PR mergeability restored by the develop sync.
- Maintainainers of auto-1143 and m1-1176-b1: refresh their rebase-drifted fingerprints in the shared ignore file (or merge), else develop's full-history push arm keeps reporting their 3 findings.
- Downstream M7 work (B1 progressive conversion) stays gated on D1/D4 ratification and #1248 reconciliation.
