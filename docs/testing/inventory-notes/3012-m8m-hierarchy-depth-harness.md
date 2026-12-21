---
inventory-delta:
  packages/maistro-core/tests: +25
---
# 3012-m8m-hierarchy-depth-harness

Twenty-five node IDs added in the new
`packages/maistro-core/tests/graph/test_m8m_hierarchy_depth_research.py` (22542 before, 22567
after), the M8-M S5 research harness for issue #3012 (slice `m8m-hierarchy-depth` of epic #912).
Nothing was removed or moved between suites, and no existing test was edited.

The harness executes real canonical `Graph -> Run -> NodeRun -> Attempt` walks at delegation depth
0 (inline), 1, 2, 3 and a fourth level that the shipped hard cap refuses, measures them from the
durable records, and freezes the numbers in a byte-stable report. The tests are the evidence
contract and the measurements:

- Evidence contract (5): the advisory-only marker, the AST import allowlist, the proof that no cap
  is passed or assigned, the pinned shipped caps (`_DEFAULT_MAX_DEPTH`, `MAX_NODE_VISITS`,
  `DelegationBudget.max_depth`), and the report's determinism across two builds.
- Depth helpers as a planning oracle (8): `compute_subgraph_depths` against the live spawn
  permission at parent depths 0–3 (4 parameters), `validate_depth`'s different question, the
  zero-production-caller + banked-ledger check, observed child launch depths against the plan, and
  the executor's persisted `synth_depth` accounting.
- Depth economics (7): every within-cap arm completes and delivers the workload; each level's fixed
  coordination cost; identical leaf work so cost differences are pure overhead; the latency proxy;
  the cap refusal and its propagation; one failing leaf sinking the whole chain; no quality gain on
  a decomposable workload.
- `subgraph` node type (2): the registry resolves it with an `executor_strategy`, and nothing — no
  node kind, no executor — consumes it.
- `agent.delegate_remote` hop (3): one real in-process delegation's cost and settlement, the hop
  budget's three allowed hops, and its independence from the depth taxonomy.
