# ATTEMPT-RETRO — L2885 stacked dependent-Run decisions (repair round: develop-sync @ 330ca84812)

## What I tried
- Resolved the named previous block: merged current `origin/develop` `330ca84812` (#2898 stale-baseline gate) into L2885; single conflict in `ATTEMPT-RETRO.md` resolved per house pattern (this lane primary, #2884 retro as appendix).
- Re-verified the ADR-081226-7248 outbox repair at `9bf24e1bc5` against reachable production behavior, trusting no prior claim: read `_decision_event_id`/`_emit_decision_event`/`_reconcile_stack_decided_events` and the approve/deny flows in `services/stacked_run_decisions.py`; inspected route 503 mapping, `Attention.tsx` disabled controls, and `chat_completion.py` correction injection.
- Ran the full battery: targeted regressions, full backend suite, fleet_comms suite, ruff check+format, and gates with CI argv — vulture-baseline, shipped-surface-truth `--require-clean`, ratchet-provenance, suite-inventory, doc-links, backlog-consistency.
- Falsification re-proven independently: swapped the pre-repair service (`git show bc82a676c1:...`) over the committed file — all 4 regressions (`*_outage_*`, `concurrent_stack_decisions_*`) FAILED — then restored the repaired file byte-identical (`cmp` verified).

## What worked
- The merge conflict was the only unresolved block; everything else validated green on the first pass, so the prior round's repair holds under re-verification.
- Falsification via controlled file swap (backup → pre-repair → run → restore → `cmp`) proves the outage/concurrency tests genuinely pin the repair, not the fixture.

## What didn't
- CI at `db8fee90c9` failed the `test` job with repeated `RuntimeError('Event loop is closed')` and starved the coverage gate ("no coverage artifacts found — every producer failed"); investigated below, not hand-waved.

## What might work next
- Residual unverified surfaces (unchanged from prior round): real-browser Attention interaction (AC1/AC4 UI side) and a genuinely multi-process restart (AC5 verified via `reset_decision_comms_cache()` SQLite-reopen proxy plus the cascade outage restart-heal test; decision durability is file-backed SQLite).
- If a stronger AC5 proof is wanted: a subscript-based restart regression and a `SqliteEventStore`-variant of the outage tests — evidence-strengthening, not defect-driven; current tests already falsify the pre-repair behavior.

## Historical appendices (full text preserved in git history)
- **L2885 repair round 1** (`9bf24e1bc5`): ADR-081226-7248 outbox reconciliation (`stkdec-<decision_id>` deterministic ids, stack-wide reconcile pass, record-derived envelopes, per-stack `asyncio.Lock`), 4 falsified regressions, inventory note +15.
- **#2889 decomposition repair round 2** (`09ad85d61e`): develop-sync house pattern established; epic-2889 slices validated.
- **#2888 decomposition lane** (`5fe850ae09`): 7 Lightning-node slices with evidence-first citations.
- **L2884 implement round 2** (`330ca84812`): stale-baseline capture tooling (`scripts/capture-baseline-provenance.py`), `quality/stale-baseline-inventory.json`, gate+verify wired into `Quality / Reachability`; 37 tests; CI failures at that head root-caused to the unwired gate, fixed without ledger grants.
