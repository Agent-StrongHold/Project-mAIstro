<<<<<<< HEAD
||||||| 2d35c37280
# ATTEMPT-RETRO — #2889 wallet-balance-model repair round 3 (auto-2889-2889-wallet-balance-model-1 @ c41c0564ea → 28fbc3e8bd)

=======
# ATTEMPT-RETRO — L2885 stacked dependent-Run decisions (develop-sync + verify round @ 4a3a72bf2b)

>>>>>>> b186f8b8f5846073278919dffdf5c220fbb86a3e
## What I tried
<<<<<<< HEAD
- Processed only assigned issue #2864 at c1fecc47aa40; starting worktree clean.
- Read supplied dispatch issue body, check-0..4.log, commerce production/tests, ADR-032 and ADR-081226-6b46, and CI exact-debt workflow.
- Ran all three exact-debt-ledger steps with RATCHET_BASE_REV=b186f8b8f5846073278919dffdf5c220fbb86a3e, plus execution-lifecycle gate.
- Ran root Ruff lint/format, commerce pytest, scoped suite inventory and git diff --check.
- Added REPAIR-2864-JOB-1be1b071.md; updated this retrospective. Preserved inherited implementation and ledgers; no new tests.
||||||| 2d35c37280
- Snapshot: one item — the lane's branch at `c41c0564ea` (slice 1 + the replay fix), mid-merge with `origin/develop` `330ca84812` (#2898 stale-baseline gate), one conflicted file. Resolved `ATTEMPT-RETRO.md` (this lane primary, L2884 appendix), committed the merge `21ff9fc51a`; `git diff --numstat origin/develop -- quality/` = 0 rows, vulture baseline byte-identical.
- Did not trust the earlier "ruff ✓ / gates ✓" retro: it was written at `715ed8eacd`; the fix commit `c41c0564ea` was never validated. Re-ran every gate with the argv grepped from `quality.yml` / `vulture-ratchet.yml` / `ci.yml`, `RATCHET_BASE_REV=origin/develop`.
- Three real failures, all introduced by `c41c0564ea` or by landing a new production module under the just-merged #2884 gate (fixed in `28fbc3e8bd`): `ruff check .` I001 in `tests/agents/_coin_ledger.py`; `ruff format --check .` on `test_wallet_balance.py:570`; `capture-baseline-provenance.py --mode verify` FAIL `_generated_from is '1628 production modules', walk says '1629'`; `check-suite-inventory.py` DRIFT `expected 21126, collected 21128`.
- Reachability baseline re-derived with `capture-baseline-provenance.py --mode capture` (never by hand). A `--only quality/reachability-baseline.json` capture DROPS the other two inventory rows — caught by row-count diff against `origin/develop`, not taken; the full capture keeps 3 rows and moves one digest.
- Inventory note `2889-wallet-balance-model.md` +31 → +33 (+27 → +29): the fix commit added the overflow-refusal and replay-recovery tests without a note.
- Environment parity mattered: `uv sync --locked --extra dev` leaves `maistro_bootstrap` unimportable (mypy `import-not-found` is environmental) and ships no `pyright`/`xenon`; CI's `--all-extras` + `uv pip install pyright xenon` made the gates real.
=======
- Resolved the named previous block first: the worktree held an in-progress merge of `origin/develop` `2d35c37280` (#2905 wallet balance) with one conflicted `ATTEMPT-RETRO.md` → resolved per house pattern (this lane primary, L2889 round-3 + L2884 appendices), committed `d47c626ac6`; `git merge-base --is-ancestor origin/develop HEAD` true; `git diff --numstat origin/develop HEAD -- quality/` = `20 0 shipped-surface-truth.json` only (this branch's own pre-existing addition), 0 rows lost.
- Merged-tree verify: `capture-baseline-provenance.py --mode verify` FAILED `quality/reachability-baseline.json: _generated_from is '1629 production modules', walk says '1630'` — the union of develop's `wallet.py` and this branch's `stacked_run_decisions.py`. Root-caused via module-set enumeration (merged `packages/*/src` set == develop's + the branch's new module; plain `check-reachability.py` green at 1630/75, so the new module is reachable and the unreachable multiset is unchanged).
- Sanctioned fix: full `capture-baseline-provenance.py --mode capture` (never `--only`) → 2 files, 2 lines (count 1629→1630; stale-baseline frontier digest); committed `4a3a72bf2b` with the reasoning.
- Full battery on the merged tree: ruff check + format (8036 files); `test_stacked_run_decisions.py` 16 passed; `packages/maistro-core/tests/fleet_comms` 90 passed; `tests/` tree 7376 passed/141 skipped; hive backend 5444 passed/122 skipped; `tests/test_capture_baseline_provenance.py` 37 passed untraced AND 37 passed under the producer's exact condition (`coverage run --branch --source=scripts … --timeout=30`, 69.3s); gates with CI argv: stale-baselines ok 3, capture verify ok, suite-inventory ok 21, test-duplicates ok, doc-links ok, ratchet-provenance OK (RATCHET_BASE_REV=origin/develop, 60 consumers), shipped-surface-truth --require-clean ok, vulture CI argv 1195→1195, diff-coverage (`coverage.xml --base 2d35c37280`) ok — 5 changed files, 2 exempt test files, all measured ≥ 90% lines / 80% branches.
- Re-confirmed the 5 AC→test mapping in the current tree: AC1 L177, AC2 L207/L245/L281, AC3 L412 (+L467), AC4 L372 + route 409 (`routes/attention.py:160`) + TSX `disabled={!canMutate || !node.can_approve}` (L188, blocked-by text L175), AC5 L513 (+ outage-heal restarts L881/L936).
>>>>>>> b186f8b8f5846073278919dffdf5c220fbb86a3e

## What worked
<<<<<<< HEAD
- Provenance PASS (60 consumers), shipped-surface truth PASS, Vulture PASS (1190 findings, 0 unclassified, commerce-unused-function 0).
- Ruff lint and format PASS; commerce suite 128 passed; inventory confirms 128 unique tests and no duplicates.
- Preflight production code validates both local artifacts and refuses remote URLs; passing shell tests exercise that behavior.
- Verified actual trusted merge-base is 2d35c37280b8, despite supplied develop tip being b186f8b8f584.
- Existing inventory delta +128 accurately matches measured collection; no ledger amendment justified.
||||||| 2d35c37280
- Merge resolution + ledger check: `git merge-base --is-ancestor origin/develop HEAD` true; quality/ numstat vs develop after repair = exactly `1 1 reachability-baseline.json`, `1 1 stale-baseline-inventory.json`.
- Green with CI argv at `28fbc3e8bd`: ruff check/format (8033 files); vulture 1195→1195 exit 0; ratchet-provenance (60 consumers) + shipped-surface-truth exit 0; reachability 1629/75 (unreachable multiset identical to develop); stale-baselines ok 3; capture `--mode verify` ok 3; promotion-surface ok; suite-inventory 21128 ok; radon 124→124; xenon 124 blocks = baseline, 0 module/average; mypy --strict 927 files clean; pyright 22 ≤ baseline 23, 0 in slice files; interrogate 60.9% ≥ 46; diff-coverage ok (`types/wallet.py` 47/47, `protocols/coins.py` 29/29 lines, 0 partial branches); doc-links, test-duplicates, backlog, branch-independence, workflow-inventory, model-egress/direct-effects, merge-markers all exit 0.
- Behavioral acceptance through the public `maistro.protocols` path: `PrincipalBalance` fields exactly the 5 named; allocate carves 5000 of 10000 and debits the parent exactly, cap derives; transfer replay returns the original receipt and moves once; view attenuation, foreign cap and unknown principal each refuse with the documented exception. Suites: slice + fitness 46 passed; `packages/maistro-core/tests` 19687 passed / 1432 skipped / 9 xfailed (19 min); root `tests/` 7377 passed (16 min, includes #2884's production-tree verify test, which the re-capture fixed).
=======
- The conflict resolution was the only unresolved block; the prior rounds' repairs (timeout marker `b52a6a78d1`, outbox reconciliation `9bf24e1bc5`, provenance refresh `1881b9e7b9`) all held under re-verification on the merged tree with zero code changes needed.
- Module-set enumeration (`git ls-tree` comm of `packages/*/src` paths) identified the +1 module in one step instead of guessing; the capture tool then re-derived the generated half legally, no hand edits.
- The diff-coverage gate is green with the two covering suites (backend + fleet_comms) as producers; test files are exempt by declaration.
>>>>>>> b186f8b8f5846073278919dffdf5c220fbb86a3e

## What didn't
<<<<<<< HEAD
- Lifecycle gate exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Read typo returned `ENOENT: no such file or directory` for packages/commerce/services/commerce.py; corrected source reads use packages/commerce/src/commerce/services/commerce.py.
- Widget tests assert metadata, not authorized action execution; live BookMaker-to-Lulu DoD remains UNVERIFIED because generated PDFs/stub HTTP are not live evidence.
- SecretBackend tests call private `_ensure_client`; service checks `is_configured` before submission, so public secret-only service acceptance is UNVERIFIED.
- Named exact-debt failure was not reproducible. Prior-authorization policy prevents branch-local lifecycle self-approval; no bypass attempted.
||||||| 2d35c37280
- `capture-baseline-provenance.py --mode capture --only quality/reachability-baseline.json` → `git diff --stat`: `quality/stale-baseline-inventory.json | 22 +--------------------` (the model-egress and golden-manifest rows vanished). Re-ran the full capture; the inventory then differed from develop by one sha256 only.
- Before the all-extras sync: `uv run mypy --strict packages/maistro-core/src` → `Cannot find implementation or library stub for module named "maistro_bootstrap.cli"`; `uv run pyright` → `Failed to spawn: pyright`; xenon likewise. Not code defects — the local venv lacked what CI installs.
- Not run: `check-ac-state.py --run-tests --ratchet` and the PostgreSQL/MinIO coverage producers (need services); the diff-coverage figure above rests on the maistro-core producer alone, which exercises every touched src file.
=======
- `tests/test_prod_postgres_probe_live.py::test_first_boot_ready_only_after_init_completed` failed once inside the full-tree run and once in a file-level run, then passed in isolation (40.15s) — live-Docker readiness window vs host load (5+ other lanes' Postgres containers running). Not branch-caused: the branch has 0 commits touching that file; with the producer's env (`MAISTRO_PROD_PROBE_DOCKER=0`) all 3 probe legs skip (0.27s), matching the CI job that red'd. Left as environmental; did not touch the test.
- Residual (accepted by 3 prior retros): no real-browser stacked-panel interaction spec; AC5 proven via `reset_decision_comms_cache()` + SQLite reopen proxy, not a separate OS process.
>>>>>>> b186f8b8f5846073278919dffdf5c220fbb86a3e

## What might work next
<<<<<<< HEAD
- Authorized policy owner separately lands lifecycle approval on trusted develop; rerun unchanged gate against the resulting integration base.
- Add public-service secret-only submission regression coverage and repair lazy credential admission without introducing another authorization path.
- Connect widget actions to canonical authorized Binding/Invocation and add allow/deny tests with required inventory delta.
- Run actual finalized BookMaker artifacts through shell to approved live Lulu sandbox, then verify hosted merge-candidate checks.
||||||| 2d35c37280
- Slice 2 (`subagent-wallet-spawn`): hand the spawned agent `PrincipalWallet(ledger, child_id)`; keep `maistro.types` a leaf (promotion closure) and add any AgentSpec field without importing from `protocols/*` inside `types/*`.
- Any slice that adds a production module must end with `capture-baseline-provenance.py --mode capture` (full, not `--only`) and a row-count diff of `quality/stale-baseline-inventory.json` against the base — the #2884 verify step fails otherwise.
- Record the inventory-note delta in the same commit as any test change; `c41c0564ea`-style follow-ups are exactly where the +2 slipped.

---
Appendix — earlier retros on this file, full text in git history: slice-1 implement round (`715ed8eacd`, what the slice built and why `maistro.types` stays a leaf) and the L2884 round-2 retro (on `origin/develop` `330ca84812`).
=======
- Merge: the named CI failure (coverage producer timeout) has local proof of fix under the producer's exact traced condition; all content gates re-proven green on the develop-merged tree.
- Optional evidence-strengthening only: Playwright e2e spec for the stacked panel; OS-process restart regression.
- If the hive cadence wall-clock characterization test ever reds a producer: genuinely machine-speed (wall-clock assertion) — do not blanket-raise ceilings for it.

---
## Historical appendices (full text preserved in git history)
- **L2889 wallet-balance-model repair round 3** (develop `2d35c37280`, #2905): re-validated `c41c0564ea`'s fix (`28fbc3e8bd`) with CI argv — ruff I001/format/stale-baseline verify fixed; reachability baseline re-derived via full capture; all gates + suites green. Gotcha: `uv sync --locked --extra dev` alone lacks `maistro_bootstrap`/pyright/xenon for gate parity — CI installs `--all-extras`.
- **L2885 verify/CI-repair round @ 1d8996fd96**: reproduced CI's 40.7s traced > 30s ceiling deterministically; fixed with `@pytest.mark.timeout(120)` (documented pattern, `tests/test_credential_authority.py:63`).
- **L2885 repair round 1** (`9bf24e1bc5`): ADR-081226-7248 outbox reconciliation, 4 falsified regressions. **L2884 round 2** (`330ca84812`): stale-baseline capture tooling + gate wiring.
>>>>>>> b186f8b8f5846073278919dffdf5c220fbb86a3e
