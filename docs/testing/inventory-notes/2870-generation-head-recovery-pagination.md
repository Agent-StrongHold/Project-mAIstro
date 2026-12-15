---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
---
# 2870-generation-head-recovery-pagination

One new node ID pins the Codex-review degenerate path of generation-head
recovery (`services/evolution.py` `_recover_generation_head`): ≥25 newer
non-Evolution Runs in the same Workspace push the outstanding completed
generation past the first 25-row page of the newest-first `list_recent_runs`
listing, where the old single-page scan answered `None` — an open cadence gate
over a pending human decision that Attention no longer shows.

- `test_evolution_generation_stack.py` (+1):
  `test_generation_head_recovery_searches_past_the_first_recent_page` (AC-19)
  admits a completed evolve generation through the real canonical seam, floods
  the Workspace with 25 newer `schedule`-source Runs, asserts the head is
  genuinely absent from the first page, then recovers it after clearing the
  in-memory head — the scan walks by offset until the head is found. The flood
  sorts strictly newer than the head via a 2 ms slack, so the ordering
  precondition is deterministic rather than machine-speed bound (Run ids are
  random UUIDs, so same-microsecond rows would tie-break randomly).

The marker reuses the already-declared ADR-113026-8c41 AC-19 (restart
survival of a pending generation); no new criterion is claimed and no ledger
row changes. The co-claim is recorded in the ADR's AC-19 criterion text and
`tests:` front-matter list.
