# ATTEMPT-RETRO — L2885 stacked dependent-Run decisions (develop-sync + verify round @ 4a3a72bf2b)

## What I tried
- Resolved the named previous block first: the worktree held an in-progress merge of `origin/develop` `2d35c37280` (#2905 wallet balance) with one conflicted `ATTEMPT-RETRO.md` → resolved per house pattern (this lane primary, L2889 round-3 + L2884 appendices), committed `d47c626ac6`; `git merge-base --is-ancestor origin/develop HEAD` true; `git diff --numstat origin/develop HEAD -- quality/` = `20 0 shipped-surface-truth.json` only (this branch's own pre-existing addition), 0 rows lost.
- Merged-tree verify: `capture-baseline-provenance.py --mode verify` FAILED `quality/reachability-baseline.json: _generated_from is '1629 production modules', walk says '1630'` — the union of develop's `wallet.py` and this branch's `stacked_run_decisions.py`. Root-caused via module-set enumeration (merged `packages/*/src` set == develop's + the branch's new module; plain `check-reachability.py` green at 1630/75, so the new module is reachable and the unreachable multiset is unchanged).
- Sanctioned fix: full `capture-baseline-provenance.py --mode capture` (never `--only`) → 2 files, 2 lines (count 1629→1630; stale-baseline frontier digest); committed `4a3a72bf2b` with the reasoning.
- Full battery on the merged tree: ruff check + format (8036 files); `test_stacked_run_decisions.py` 16 passed; `packages/maistro-core/tests/fleet_comms` 90 passed; `tests/` tree 7376 passed/141 skipped; hive backend 5444 passed/122 skipped; `tests/test_capture_baseline_provenance.py` 37 passed untraced AND 37 passed under the producer's exact condition (`coverage run --branch --source=scripts … --timeout=30`, 69.3s); gates with CI argv: stale-baselines ok 3, capture verify ok, suite-inventory ok 21, test-duplicates ok, doc-links ok, ratchet-provenance OK (RATCHET_BASE_REV=origin/develop, 60 consumers), shipped-surface-truth --require-clean ok, vulture CI argv 1195→1195, diff-coverage (`coverage.xml --base 2d35c37280`) ok — 5 changed files, 2 exempt test files, all measured ≥ 90% lines / 80% branches.
- Re-confirmed the 5 AC→test mapping in the current tree: AC1 L177, AC2 L207/L245/L281, AC3 L412 (+L467), AC4 L372 + route 409 (`routes/attention.py:160`) + TSX `disabled={!canMutate || !node.can_approve}` (L188, blocked-by text L175), AC5 L513 (+ outage-heal restarts L881/L936).

## What worked
- The conflict resolution was the only unresolved block; the prior rounds' repairs (timeout marker `b52a6a78d1`, outbox reconciliation `9bf24e1bc5`, provenance refresh `1881b9e7b9`) all held under re-verification on the merged tree with zero code changes needed.
- Module-set enumeration (`git ls-tree` comm of `packages/*/src` paths) identified the +1 module in one step instead of guessing; the capture tool then re-derived the generated half legally, no hand edits.
- The diff-coverage gate is green with the two covering suites (backend + fleet_comms) as producers; test files are exempt by declaration.

## What didn't
- `tests/test_prod_postgres_probe_live.py::test_first_boot_ready_only_after_init_completed` failed once inside the full-tree run and once in a file-level run, then passed in isolation (40.15s) — live-Docker readiness window vs host load (5+ other lanes' Postgres containers running). Not branch-caused: the branch has 0 commits touching that file; with the producer's env (`MAISTRO_PROD_PROBE_DOCKER=0`) all 3 probe legs skip (0.27s), matching the CI job that red'd. Left as environmental; did not touch the test.
- Residual (accepted by 3 prior retros): no real-browser stacked-panel interaction spec; AC5 proven via `reset_decision_comms_cache()` + SQLite reopen proxy, not a separate OS process.

## What might work next
- Merge: the named CI failure (coverage producer timeout) has local proof of fix under the producer's exact traced condition; all content gates re-proven green on the develop-merged tree.
- Optional evidence-strengthening only: Playwright e2e spec for the stacked panel; OS-process restart regression.
- If the hive cadence wall-clock characterization test ever reds a producer: genuinely machine-speed (wall-clock assertion) — do not blanket-raise ceilings for it.

---
## Historical appendices (full text preserved in git history)
- **L2889 wallet-balance-model repair round 3** (develop `2d35c37280`, #2905): re-validated `c41c0564ea`'s fix (`28fbc3e8bd`) with CI argv — ruff I001/format/stale-baseline verify fixed; reachability baseline re-derived via full capture; all gates + suites green. Gotcha: `uv sync --locked --extra dev` alone lacks `maistro_bootstrap`/pyright/xenon for gate parity — CI installs `--all-extras`.
- **L2885 verify/CI-repair round @ 1d8996fd96**: reproduced CI's 40.7s traced > 30s ceiling deterministically; fixed with `@pytest.mark.timeout(120)` (documented pattern, `tests/test_credential_authority.py:63`).
- **L2885 repair round 1** (`9bf24e1bc5`): ADR-081226-7248 outbox reconciliation, 4 falsified regressions. **L2884 round 2** (`330ca84812`): stale-baseline capture tooling + gate wiring.
