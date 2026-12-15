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
