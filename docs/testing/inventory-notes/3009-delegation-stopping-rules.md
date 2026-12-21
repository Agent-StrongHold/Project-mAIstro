---
inventory-delta:
  packages/maistro-core/tests: +16
---
# 3009-delegation-stopping-rules

Added `packages/maistro-core/tests/research/delegation_stopping/` (+16 tests,
0 removed) for issue #3009 (epic #912 slice `m8m-stopping-rules`):

- `test_delegation_stopping_research.py` (14 tests): delegate-vs-inline cells
  pinned from the recorded deterministic run (success/llm/tool/coordination/
  node counts per arm per workload, including the delegated dead end paying
  coordination twice), strictly-positive delegation overhead at every width
  (k+1 calls), identical tool work between arms, both latency models favoring
  inline below the crossover, dead-end reported-not-guessed, specialist
  assignment partitioning, declared-budget binding (an under-budgeted
  delegate graph cannot submit; durable `CycleBudgetExhausted` stays pinned in
  its own file), ADR-100126-b118 resolver clamps + `MAX_NODE_VISITS` ceiling +
  `GraphConfig` envelope rejection, the delegability planning-shaped answers
  (delegable / not-yet-delegable with unlock requirements / budget / blocked /
  self-elevation), and the advisory dag-shape critic's allow/deny/unavailable
  dispositions (#1191 never collapsing unavailable into allow).
- `test_machinery_inert.py` (2 tests): no `packages/*/src` module imports the
  lab, and the lab defines no scheduler/store-like execution authority.

All machinery lives in the test tree (no product-code change); the arms drive
the shipped `GraphRun`/`NodeRun` exactly as production does, and the tool
world/policy frame is shared with the #925 planning lab.
