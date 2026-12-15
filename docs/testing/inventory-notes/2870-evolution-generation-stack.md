---
inventory-delta:
  packages/hive-conductor/backend/tests: +15
---
# 2870-evolution-generation-stack

`packages/hive-conductor/backend/tests/test_evolution_generation_stack.py`
is new: 14 node IDs for stacked dependent Evolution generations and their
cascading approval (#2870 owner decision of 2026-12-13). The file pins the
section-3 decision table through the real paths — real canonical admission
(`create_run` through the same seam the cycle functions call, plus the real
`run_canonical_evolution_cycle` for the dependency edge), the real decision
stream (first-wins records, audit events, corrections), the real `run_loop`
gate, the real Attention projection and the real decision routes:

- generations link by the canonical `parent_run_id` edge, filed beneath the
  terminal parent through the designed `post_terminal_child` identity-bound
  fact (#1621) — no guard weakened, no second ledger;
- approve all approves the whole stack; approve 1, 2 leaves run 3 pending;
- deny 2 auto-denies undecided descendants (each carrying the rejection
  reason as the Agent's correction) and leaves the approved ancestor
  untouched;
- a node with an undecided parent cannot be approved (refusal records
  nothing);
- the first decision wins on a generation ask;
- the cadence holds on a pending stack (no admission attempt, honest
  `generation_gate`) and continues after the human decides, admitting the
  next generation as a canonical child;
- a rejection ends the chain: the post-denial generation roots a fresh
  approval chain (no `parent_run_id` into the rejected Run) and is
  approvable on its own chain;
- a completed generation awaiting approval survives a process restart: the
  recovered head is the newest completed evolve Run (newest-first
  recent-runs page), and a denied head is never resurrected — recovery
  answers None so the next cycle roots a fresh chain;
- a rejection's correction is the next generation's declared, durable cycle
  input (`evolve_rejection_correction` provenance on the tournament path;
  `test_pack_search_domain.py` pins the pack path's consumption in every
  proposed trial's origin detail, +1 ID);
- the pending stack surfaces as one Attention item with chain evidence and
  decision hrefs, and leaves Attention once decided;
- the decision routes require an authenticated actor (403 anonymous) and map
  unknown-run to 404, already-decided/unapprovable to 409.

The 2026-12-13 actor amendment (Section 1/2) is covered by the updated
`test_evolution_cadence_charter.py` decision-table tests (same 11 IDs, now
resolved against the Workshop Agent's `workspace-agent:` delegation and the
`agent-authorized` / `no agent authority` status token); no net ID delta
comes from that file.

## Verification limits

- The cadence-hold test elides only the evo-module's own 300 s cadence sleep
  (a module-scoped clock shim); the executor's lease heartbeats keep real
  wall-clock behavior, so the test drives real cycles at real timing.
- Decision-stream durability backing (a durable store composed into the
  hive registry) is the open #2828 composition work; these tests run the
  real stream with its process-local default, as production does today.
