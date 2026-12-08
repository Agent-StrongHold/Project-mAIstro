---
inventory-delta:
  packages/hive-conductor/backend/tests: +3
---
# 2723 Referral settlement status projection recovery (+3)

Repair round (head 54d62d2d3a, issue #2723 closeout box b): the independent
review of the previous round found that the reversal receipt and the stored
settlement status are separate durable writes, and that neither of the two
remedies the issue box demands was in the tree:

- the replay path early-returned the original receipt **without re-applying**
  the interrupted status projection, and
- the status every read reports was the **stored** projection, not something
  derived from the authoritative ledger — so a crash between the receipt
  write and the projection write left a stale "settled" row readable
  indefinitely (the pre-repair behavior is pinned by the probe in this
  round's evidence: after the crash `get_settlement(...).status` reads
  `settled`, and a same-event replay leaves the raw stored row `settled`).

Both halves of the box's demand are now in the tree, each with a
reproduction-first regression case (`test_referral_settlement.py` +3):

- **Derived reads** (`test_status_reads_derive_from_the_durable_reversal_receipts`):
  every read projection (`get_settlement`, `get_settlement_by_id`,
  `get_settlements_for_referrer`) now overlays the status derived from the
  durable reversal receipts — the same authoritative log the balance derives
  from — so no read can retain stale settled status even with no replay at
  all. The case simulates the crash (durable receipt, projection write
  lost), asserts the derived reads flip to `REVERSED` while an unreversed
  settlement in the same projection still reads `SETTLED` (per-settlement,
  not blanket), the balance nets to zero, and a cold boot holds the
  derivation.
- **Replay repair** (`test_same_event_replay_repairs_a_projection_interrupted_after_the_receipt`):
  the replay of the winning reversal event — the retry a billing provider
  always sends — now re-applies the interrupted projection before returning
  the original receipt, converging the stored row itself. The case asserts
  the *raw stored document* (not a derived read) so the repair, not the
  derivation, is what the case proves, and that no second correction
  identity is minted. `reverse_settlement` also converges the projection in
  the adopt-a-foreign-receipt branch (a receipt another worker inserted).
- **Dangling claim pin** (`test_claim_interrupted_by_a_crash_pays_once_and_refuses_a_second_attribution`):
  characterization for the second review finding — a crash after the
  durable referee claim but before the settlement insert leaves a claim with
  no settlement. The original attribution's replay self-heals (finds its own
  claim) and pays exactly once; a *different* attribution for the same
  customer stays refused with nothing recorded. Fail-closed is deliberate
  and now pinned: the insert-once claim cannot distinguish a crash from a
  concurrent writer, so it refuses rather than risk a second reward.

No decision path reads the stored status (the exactly-once decisions are the
insert-once primitives), so derivation changes only what is reported, not
what is recorded. The stored projection write remains for raw-store
inspection and is now idempotent under a single named seam
(`_project_reversal_status`) used by the insert path, both replay paths, and
the crash-simulation in the tests.
