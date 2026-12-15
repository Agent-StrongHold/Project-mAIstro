# ATTEMPT-RETRO — L2885 stacked dependent-Run decisions (auto-2885-2885-stacked-dependent-run-decisions-in @ 9bf24e1bc5)

## What I tried
- Salvaged the uncommitted per-stack `asyncio.Lock` diff from the prior attempt, reworded its docstring to the provable rationale (snapshot/atomicity, not the unreachable "descendant under denied ancestor" claim), and kept it.
- Implemented the ADR-081226-7248 outbox/reconciliation repair the prior retros converged on for AC2: canonical stacked-decision events now use deterministic ids `stkdec-<decision_id>` derived from the durable #2828 record (`_decision_event_id`), `_emit_decision_event` builds envelopes from the record (outcome/reason/lane/revision) not the request, and append failures wrap into `CanonicalEventSpineUnavailable` (route 503).
- Added `_reconcile_stack_decided_events`: every decide action first re-emits each decided stack node's event idempotently through the canonical store's `event_id` dedupe (the decision stream is the outbox; no second store/authority). Causation for cascade events derives from the ancestor's decision record, so it is exact across attempts and restarts.
- Fixed a real hole found while testing: a target-scoped reconcile misses `approve_all` retries (no pending targets → early return) — the stack-wide pass heals regardless of target selection.
- Added 4 falsified regressions in `test_stacked_run_decisions.py`: deny-direct outage heal, approve mid-stack outage heal, cascade outage heal after restart, and lock serialization (probe store + phase spy). Updated `docs/testing/inventory-notes/2885-stacked-run-decisions.md` (+15).
- Validation: ruff check/format clean; full `packages/hive-conductor/backend/tests` 5440 passed/125 skipped; fleet_comms + attention projection green; suite inventory ok (5564 identities, note matches); check-{merge-markers,route-permissions,shipped-surface-truth(--require-clean),ratchet-provenance,vulture-baseline(CI argv)} all ok, vulture 1195=1195 (no new debt).

## What worked
- Falsification discipline: each new test was run against `git show HEAD:` service and failed verbatim (raw `OSError` escaped pre-repair; unlocked phases interleave `list, list, emit…`), then the repaired file was restored byte-identical (`cmp` verified). No destructive git ops.
- Predicate-based fault injection (`fail_when` on the envelope) kept the outage on the exact emission under test despite preceding idempotent reconciliation appends.
- The dedupe-on-`event_id` behavior of both `InMemoryEventStore` and `SqliteEventStore` made the outbox repair a pure service-level change (no core changes, no new gate debt).

## What didn't
- Driver logs absent in the job dir ("ls: cannot access '.../check-*.log'") — all validation re-run locally; no prior claim trusted.
- First reconcile design (emit-on-echo inside the target loops) was wrong: probe showed `affected_run_ids` correct but run-2's event missing on `approve_all` retry because target selection returns `[]` once nothing is pending. Replaced with the stack-wide pass.
- Browser rendering (AC1) and a real full-service process restart (AC5) remain unexecutable in this environment; proven at route/service level only, as prior retros reported.

## What might work next
- If deeper durability proof is wanted: a regression that runs the retry through a genuinely new process (subscript) instead of `reset_decision_comms_cache()`, and a `SqliteEventStore`-based variant of the outage tests (current ones use the in-memory canonical store).
- Remaining unverified surfaces: real-browser Attention interaction (AC1/AC4 UI side); everything server-side is test-pinned.
- Merge note: branch is develop-synced at 5fe850ae09 (merge commit bc82a676c1); re-sync before integration if develop moves.

## Historical appendices (full text preserved in git history)
- **#2889 decomposition repair round 2** (`09ad85d61e`): develop-sync conflict resolution house pattern established here; validated `docs/planning/epic-2889-slices.json` (7 slices) + quality-ledger drift zero.
- **#2888 decomposition lane** (`5fe850ae09`): 7 Lightning-node slices with evidence-first file:line citations (`docs/planning/epic-2888-slices.{md,json}`).
