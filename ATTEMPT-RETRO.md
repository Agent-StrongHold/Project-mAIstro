# Attempt Retrospective — Issue #2830

## What I tried
- Migrated all three raw model HTTP callers in `maistro-rsi` (`gateway.py`, `free_router.py`, and both sites in `autorun.py`) onto the approved `maistro.capabilities.providers.llm_gateway.execute_model_chat` seam and pruned the three migrated entries from `quality/model-egress.json` and `quality/direct-effect-call-sites.json`.
- Implemented `packages/maistro-rsi/src/maistro_rsi/pack_proposal.py` (exported in `__init__.py` and wired into `cli.py` via `recover-proposals`) covering: pack-driven lane proposals validated by `inspect_pack_manifest` (no `maistro_bootstrap.builders` imports), canonical `Invocation` telemetry refinery, fail-closed validation (`ProposalEvalEvidence`/`EvalSummary`, sandboxed tests, Warden `quarantine_scan`, optional `FusionJudge`), tier promotion gated by the operator-recorded activation contract file + matching eval + shared M4 `PromotionContract`, write-ahead crash-safe staged apply & idempotent recovery, chartered unattended principal (`svc-rsi-refinery`, excluding activate/promote grants), and durable JSONL audit chain (`telemetry -> proposal -> eval -> decision`).
- Added 21 tests in `packages/maistro-rsi/tests/test_pack_proposal.py`, updated affected gateway/free_router/autorun/intervention tests to the governed `execute_model_chat` seam, and recorded `docs/testing/inventory-notes/2830-rsi-pack-proposal-rework.md`.

## What worked
- `RATCHET_BASE_REV=b5f8b725a95f uv run python scripts/check-model-egress.py`: passed (`16 -> 13` callers, `0` remaining in `maistro-rsi`; `46` direct-effect call sites, `0` in `maistro-rsi`).
- Full `packages/maistro-rsi/tests` suite: `1918 passed, 4 skipped` (before +5 edge tests; +21 total = 1927 collected, `163 passed` across targeted + new suites with `pack_proposal.py` at 97% branch coverage).
- Gate unit tests (`tests/test_check_model_egress.py`, `tests/test_check_promotion_surface.py`, `tests/test_check_enumerations.py`): `93 passed`.
- All static/ratchet gates passed: `ruff check .`, `ruff format --check .`, `check-reachability.py` (75 unreachable unchanged), `check-promotion-surface.py` (ok), `check-radon-baseline.py` (124->124), `check-vulture-baseline.py` CI-exact args (1196->1196), `check_enumerations.py`, `check-suite-inventory.py` (1927), `check-merge-markers.py`, `check-doc-links.py`.

## What didn't
- First draft of `pack_proposal.py` tripped `check-radon-baseline.py` (5 functions at C(11)-C(20)), `check-vulture-baseline.py` (10 unused declarative fields/methods), and `pack_proposal.py` line coverage at 87% (<90% diff-coverage floor).
- Resolved by decomposing helpers (`_partition_grants`, `_threshold_signal`, `_latest_entry`, `_eval_metadata`, `_read_contract_payload`, `_validation_matches_proposal`), consuming every field in audit/integrity paths, and adding 5 fail-closed edge/apply tests (lifting `pack_proposal.py` to 97%).
- Note on ledgers: shrinking `quality/model-egress.json` and `quality/direct-effect-call-sites.json` was required by the two-way egress ratchets (`candidate inventory is stale; this module no longer performs direct egress`); no debt-expansion or grant files were modified.

## What might work next
- Run an owner walkthrough of `maistro-rsi recover-proposals` and the pack-proposal promotion gate against a real operator-recorded activation contract file.
- If a future slice retires `local_loop.py` and `maistro_bootstrap.builders` entirely, migrate existing `LocalRsiLoop` callers and tests onto `pack_proposal` in a dedicated breaking-retirement PR.
