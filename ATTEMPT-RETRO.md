# ATTEMPT-RETRO — L2885 stacked dependent-Run decisions (verify/CI-repair round @ 1d8996fd96)

## What I tried
- Snapshot: issue #2885 only; head `1d8996fd96` (develop merge `6f05de8bcd` already in history; re-fetched origin/develop — still `330ca84812`, so no sync needed). Read driver checks (`check-0..4.log`): uv sync, ruff check, ruff format, targeted suite (16 passed), suite inventory — all green.
- Verified all 5 ACs against production code, not prior claims: `stacked_run_decisions.py` (prefix/ancestor validation, cascade, outbox reconcile, corrections reader), `routes/attention.py` (403/404/409/400/503), `services/attention.py` (`_stacked_run_items` one-item collapse removing member `hitl_node_run` rows), `chat_completion.py` (corrections section on next turn), `Attention.tsx` (`disabled={!canMutate || !node.can_approve}`, blocked-by text), `decision_store.py` (`check_same_thread=False` + `_lock`).
- Re-ran acceptance suites: `test_stacked_run_decisions.py` 16 passed; mapped each AC to its named test (AC1 L177, AC2 L207/245/281, AC3 L412, AC4 L372, AC5 L513) and read the bodies (exact `run_id`/`correlation_id`/`causation_id`, restart via `reset_decision_comms_cache()`, 409 details).
- Reproduced the named CI gate failure locally under the producer's exact condition (`coverage run --source=scripts -m pytest tests/test_capture_baseline_provenance.py --timeout=30`): 40.7s > 30s ceiling on `test_the_registered_production_inventory_verifies` — deterministic, not runner flake.
- Fix: `@pytest.mark.timeout(120)` on the two full-derivation tests in `tests/test_capture_baseline_provenance.py` with a measurement-stating comment — the repo's documented pattern (`tests/test_credential_authority.py:63`, pyproject marker registry). Proved: 37 passed under the exact producer condition (traced, `--timeout=30`); untraced 37 passed in 38s.
- Documented in `docs/testing/inventory-notes/2885-stacked-run-decisions.md` (CI-repair note); suite inventory unchanged (21 suites match — no test added/removed).

## What worked
- The tracer reproduces the CI red locally (40.7s vs 30s), so the repair is evidence-driven, not guessed: the derivation-heavy test legitimately exceeds the producer ceiling under tracing.
- The per-test marker is the sanctioned mechanism: `timeout` is a registered pyproject marker; precedent exists for exactly this failure mode (same producer ceiling, same "stated margin" comment style).
- All 5 ACs re-proven through real routes/stores/events with falsification tests in the suite (lock removal, outage injection).
- `/tests/` paths are exempt from the diff-coverage gate (`scripts/check-diff-coverage.py` EXEMPT), so this round's test-file edit cannot red that gate.

## What didn't
- Prior rounds' "machine-speed variance, do not chase" diagnosis was half-right: untraced the test is 14-17s (passes), but under the producer's `--source=scripts` tracer it is 40.7s — over the ceiling deterministically. Waiting for CI luck would keep reding the merge queue.
- Residual (accepted by 3 prior retros): no real-browser stacked-panel interaction spec; AC5 proven via `reset_decision_comms_cache()` + SQLite reopen proxy, not a separate OS process.

## What might work next
- Merge: all named CI-gate failures have local proof of fix; content gates (ruff/format/inventory/diff-coverage-exempt) green.
- Optional evidence-strengthening only: Playwright e2e spec for the stacked panel; OS-process restart regression.
- If the hive cadence wall-clock characterization test (`test_evolution_cadence_charter.py`, ~50s alone) ever reds a producer: that one is genuinely machine-speed (wall-clock assertion), needs its own discussion — do not blanket-raise ceilings for it.

---
## Historical appendices (full text preserved in git history)
- **L2889 wallet-balance-model repair round 3** (develop `2d35c37280`, #2905): resolved the preserved develop-sync conflict (this lane primary, L2884/L2889 appendices). Re-validated `c41c0564ea`'s fix (`28fbc3e8bd`) with CI argv — three real failures (ruff I001 `_coin_ledger.py`, format `test_wallet_balance.py:570`, stale-baseline verify `1628 vs 1629 modules`) — reachability baseline re-derived via `capture-baseline-provenance.py --mode capture` (full, never `--only`, which drops inventory rows); inventory note `2889-wallet-balance-model.md` +31→+33; all quality gates + suites green at `28fbc3e8bd`. Gotcha: `uv sync --locked --extra dev` alone lacks `maistro_bootstrap`/pyright/xenon for gate parity — CI installs `--all-extras`.
- **L2884 stale-baseline round 2** (`330ca84812`): capture tooling + gate wiring, 37 tests.
- **L2885 repair round 1** (`9bf24e1bc5`): ADR-081226-7248 outbox reconciliation, 4 falsified regressions.
