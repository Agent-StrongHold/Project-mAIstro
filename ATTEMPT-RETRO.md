# ATTEMPT-RETRO — #2866 round 20 (L2866): verifier+writer re-validation at head 6d5d8b8456

## What I tried
- Frozen scope: issue #2866 at 6d5d8b8456, base 330ca84812cf0ec04d6b28044772de45d4030ffd; existing implementation (unchanged since rounds 11–18) plus adjacent registry tests only. No GitHub mutations, no dependency expansion.
- Initial `git log --oneline -20` / `git diff --stat` / `git status` confirmed committed salvage and a clean tree. Job dir supplied **no `check-*.log` files** (14th consecutive round; manifest `checks: []`) → battery executed fresh first-hand.
- Re-proved the external blockers before anything else: `git fetch origin` → origin/develop = 330ca84812 = the assigned base (nothing to merge — the prior worker block is NOT a develop-sync conflict); `git merge-base --is-ancestor 9fbbb8cf0e8d origin/develop` → NOT contained (#2859 still open/draft); non-test grep over `packages/*/src --include='*.py'` for `canvas\.studio|catalog\.books|commerce\.fulfillment` → no matches. Checked the only new remote ref, merge-queue branch `gh-readonly-queue/develop/pr-2905-330ca84812…` = "Per-Principal Balance & CoinLedger Integration (#2905)" — unrelated to this issue's dependencies. Dispatch snapshot confirms #2861/#2863/#2864/#2865 all open.
- Ran the bounded battery (per round 19's handoff instruction, dependencies unchanged): focused `uv run pytest packages/hive-conductor/backend/tests/{test_workspace_patterns,test_module_registry}.py -x -q`; `uv run ruff check .`; `uv run ruff format --check .`; CI-exact `python scripts/check-suite-inventory.py`; `git diff --check`.
- Re-ran the 9/9 functional probes (`/tmp/probe2866_r11.py` re-read in full before use, out of tree, via `uv run python` from the repo root — bare `python3` fails on `maistro.branding`, an environment not product issue).
- Changed only the two handoff docs. No tests added/removed/renamed → no inventory-note delta (suite-inventory gate confirms 21 suites match).

## What worked
- Focused tests: **103 passed, 2 warnings, 7.17s** (identical count to round 19). Ruff check: All checks passed! Format check: 8035 files already formatted. Suite-inventory gate: `ok: 21 suite(s) match the recorded inventory`, duplicate evidence 0. `git diff --check` clean; `git status` clean after every step.
- AC-1: document schema/refusals pass (test_workspace_patterns.py:157,214–346); probes re-prove `UnknownPackage('catalog.books')`, `IncompatibleHostVersion` for `core.design >= 99.0.0`, `UnknownWidget`, forward `schema_version=2` refused.
- AC-2 on the first-party surface: import → export → re-import → export **byte-stable 1336 B, sha256 `67ac7dbd5cd2db0b`** (identical to rounds 11–18), layout persisted (8 regions), template `ws-probe:probe.studio.graph` v1, seed intact; raw-string import refused.
- AC-3 as data: BookMaker 5 gates in issue order, agent→gate edge per step, `requires_modules` = canvas.studio+catalog.books+commerce.fulfillment; seed = POC `dragons_new_friend.yaml` verbatim (5466 chars, sha256 `b885181b5b6c423e`).
- AC-4 structural clause holds: branch delta contains 0 frontend/shell files — the shell gained no BookMaker-specific code.

## What didn't
- The product DoD remains externally blocked, unchanged from rounds 11–19: live `import_pattern(bookmaker)` honestly refuses `UnknownPackage('canvas.studio')` (probe 9; HTTP 422 asserted at test_workspace_patterns.py:724–731), because canvas.studio/catalog.books/commerce.fulfillment are registered by open #2863/#2864/#2865 (no PRs), and the shell contracts come from unmerged draft #2859. Worksurface materialization stays deferred at workspace_patterns.py:59–68. AC-4 visual regression, consent-gated dictation and the finalized-PDF → lossless re-import DoD remain UNVERIFIED — no owning-lane artifact exists to verify against, and fabricating test-only registrations is prohibited.

## What might work next
- Owning lanes land #2859 and #2861/#2863/#2864/#2865 → this lane merges develop (re-running `capture-baseline-provenance.py --mode capture` if the module count changes — never hand-edit), implements worksurface materialization through the canonical composition authority, and executes authenticated BookMaker import → five approvals → finalized PDF → export/re-import plus real-canonical-state visual regression.
- Until those dependencies change, retain BLOCKED rather than scheduling another unchanged full-battery validation round; bounded re-proof of the same head adds no information. This committed handoff is not integration approval.

---
Appendix — retro inherited from `origin/develop` (lane L2889, #2889 wallet-balance-model repair round 3), full text preserved verbatim below.

# ATTEMPT-RETRO — #2889 wallet-balance-model repair round 3 (auto-2889-2889-wallet-balance-model-1 @ c41c0564ea → 28fbc3e8bd)

## What I tried
- Snapshot: one item — the lane's branch at `c41c0564ea` (slice 1 + the replay fix), mid-merge with `origin/develop` `330ca84812` (#2898 stale-baseline gate), one conflicted file. Resolved `ATTEMPT-RETRO.md` (this lane primary, L2884 appendix), committed the merge `21ff9fc51a`; `git diff --numstat origin/develop -- quality/` = 0 rows, vulture baseline byte-identical.
- Did not trust the earlier "ruff ✓ / gates ✓" retro: it was written at `715ed8eacd`; the fix commit `c41c0564ea` was never validated. Re-ran every gate with the argv grepped from `quality.yml` / `vulture-ratchet.yml` / `ci.yml`, `RATCHET_BASE_REV=origin/develop`.
- Three real failures, all introduced by `c41c0564ea` or by landing a new production module under the just-merged #2884 gate (fixed in `28fbc3e8bd`): `ruff check .` I001 in `tests/agents/_coin_ledger.py`; `ruff format --check .` on `test_wallet_balance.py:570`; `capture-baseline-provenance.py --mode verify` FAIL `_generated_from is '1628 production modules', walk says '1629'`; `check-suite-inventory.py` DRIFT `expected 21126, collected 21128`.
- Reachability baseline re-derived with `capture-baseline-provenance.py --mode capture` (never by hand). A `--only quality/reachability-baseline.json` capture DROPS the other two inventory rows — caught by row-count diff against `origin/develop`, not taken; the full capture keeps 3 rows and moves one digest.
- Inventory note `2889-wallet-balance-model.md` +31 → +33 (+27 → +29): the fix commit added the overflow-refusal and replay-recovery tests without a note.
- Environment parity mattered: `uv sync --locked --extra dev` leaves `maistro_bootstrap` unimportable (mypy `import-not-found` is environmental) and ships no `pyright`/`xenon`; CI's `--all-extras` + `uv pip install pyright xenon` made the gates real.

## What worked
- Merge resolution + ledger check: `git merge-base --is-ancestor origin/develop HEAD` true; quality/ numstat vs develop after repair = exactly `1 1 reachability-baseline.json`, `1 1 stale-baseline-inventory.json`.
- Green with CI argv at `28fbc3e8bd`: ruff check/format (8033 files); vulture 1195→1195 exit 0; ratchet-provenance (60 consumers) + shipped-surface-truth exit 0; reachability 1629/75 (unreachable multiset identical to develop); stale-baselines ok 3; capture `--mode verify` ok 3; promotion-surface ok; suite-inventory 21128 ok; radon 124→124; xenon 124 blocks = baseline, 0 module/average; mypy --strict 927 files clean; pyright 22 ≤ baseline 23, 0 in slice files; interrogate 60.9% ≥ 46; diff-coverage ok (`types/wallet.py` 47/47, `protocols/coins.py` 29/29 lines, 0 partial branches); doc-links, test-duplicates, backlog, branch-independence, workflow-inventory, model-egress/direct-effects, merge-markers all exit 0.
- Behavioral acceptance through the public `maistro.protocols` path: `PrincipalBalance` fields exactly the 5 named; allocate carves 5000 of 10000 and debits the parent exactly, cap derives; transfer replay returns the original receipt and moves once; view attenuation, foreign cap and unknown principal each refuse with the documented exception. Suites: slice + fitness 46 passed; `packages/maistro-core/tests` 19687 passed / 1432 skipped / 9 xfailed (19 min); root `tests/` 7377 passed (16 min, includes #2884's production-tree verify test, which the re-capture fixed).

## What didn't
- `capture-baseline-provenance.py --mode capture --only quality/reachability-baseline.json` → `git diff --stat`: `quality/stale-baseline-inventory.json | 22 +--------------------` (the model-egress and golden-manifest rows vanished). Re-ran the full capture; the inventory then differed from develop by one sha256 only.
- Before the all-extras sync: `uv run mypy --strict packages/maistro-core/src` → `Cannot find implementation or library stub for module named "maistro_bootstrap.cli"`; `uv run pyright` → `Failed to spawn: pyright`; xenon likewise. Not code defects — the local venv lacked what CI installs.
- Not run: `check-ac-state.py --run-tests --ratchet` and the PostgreSQL/MinIO coverage producers (need services); the diff-coverage figure above rests on the maistro-core producer alone, which exercises every touched src file.

## What might work next
- Slice 2 (`subagent-wallet-spawn`): hand the spawned agent `PrincipalWallet(ledger, child_id)`; keep `maistro.types` a leaf (promotion closure) and add any AgentSpec field without importing from `protocols/*` inside `types/*`.
- Any slice that adds a production module must end with `capture-baseline-provenance.py --mode capture` (full, not `--only`) and a row-count diff of `quality/stale-baseline-inventory.json` against the base — the #2884 verify step fails otherwise.
- Record the inventory-note delta in the same commit as any test change; `c41c0564ea`-style follow-ups are exactly where the +2 slipped.
