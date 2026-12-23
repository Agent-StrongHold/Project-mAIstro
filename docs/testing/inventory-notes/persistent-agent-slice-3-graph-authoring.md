---
inventory-delta:
  packages/maistro-core/tests: +10
---
# persistent-agent-slice-3-graph-authoring

Delta-key note: the original front matter recorded the sub-path
`packages/maistro-core/tests/agent_session`, which has no collection recipe in
`scripts/check-suite-inventory.py` (the ledger gates suite keys, and the
`maistro-core/tests` recipe already collects this subdirectory). The key was
repaired to the parent suite in the #3196 production-wiring change; the
count is untouched.

Added `packages/maistro-core/tests/agent_session/test_authoring.py`
(+10 tests, 0 removed) — the graph-authoring path of the persistent agent
(`docs/architecture/persistent-agent.md` §1 duty 3, §7 build step 3; issue
#3222, slice 3): plan → proposal → promotion → durable run, audited end to
end. Per the slice's scope, the tests ride the in-memory reference stores
(`InMemoryAgentSessionStore`, `InMemoryProposalStore`,
`InMemoryGraphTemplateStore`) plus one test-local completion of
`InMemoryDurableRunStore` (see below); the planner is a deterministic fake
satisfying the `GraphPlanner` Protocol — no LLM, per the slice's no-LLM
boundary.

Coverage:

- Happy path as one audit trail: a PROPOSED proposal with the genesis base
  (`base_version=1`, `base_content_hash=""`), promotion through
  `promote_audited` (attempt + committed audit events asserted) to an active
  template at version 2, an APPLIED proposal, a QUEUED durable run
  attributed to the session user with paired goal binding, GoalContext
  projection of the run provenance (`goal_context_of`), the run's
  `source_template` citing the exact promoted version, one ledger entry
  with the empty baseline, and the three actions (graph.author /
  graph.promote / graph.run) newest-first with the shared
  `{goal_id, proposal_id, graph_hash}` reason.
- Re-launch dedup: re-running the same promoted version mints another run
  but not another ledger iteration (the ledger is the version chain, not
  the run log).
- Invalid planner output refused with a FAILED action and nothing
  registered: a dangling edge (refused at Graph construction) and an
  unregistered node kind (refused by the shared DAG validator, findings
  recorded in the action detail).
- Never edit an active graph in place: a byte-identical plan is refused
  (`InPlaceEditRefused`); a changed plan becomes the next *version* (base
  version/hash anchored on the live head, head content unchanged), and the
  ledger chain follows (entry N's candidate is entry N+1's baseline, in the
  graph-hash space the proposal/ledger/audit reasons share).
- Evidence fence: a hollow proposal cannot be promoted — the proposal
  store's `ProposalEvidenceMissing` propagates, a FAILED graph.promote
  action records the refusal, and no template version is registered.
- Pipeline gates: an unapplied proposal cannot launch; a proposal from
  another workspace is refused for a foreign session; a CLOSED session
  cannot author (the planner is never even asked).
- HITL: a run reaching a human pause produces exactly one
  `AWAITING_CONFIRMATION` action (idempotent second call returns the same
  row), while the durable record itself is left untouched — the answer flow
  stays `submit_hitl_answer`'s, deliberately not rebuilt here.

Runtime paths: the service under test is the real
`GraphAuthoringService` over the real in-memory stores; the pause is
simulated by persisting a PAUSED record through the real
`InMemoryDurableRunStore.update` with the same pause-entry shape the
runtime writes. Node kinds are registered test kinds
(`authoring.test_a`/`_b`), mirroring `tests/graph/test_dag_validator.py`,
because the shared DAG validator checks kinds against the live registry and
per-edge schema compatibility. Ordering assertions use 5 ms sleeps between
appends (the conformance suites' µs-resolution discipline).

Seam corrections carried by this change (source, not tests):

- `agent_session/model.py`: `AgentRunLedgerEntry.baseline_graph_hash` now
  accepts the exact empty string (genesis — first authoring has no
  incumbent; the slice-3 task spells this convention and the proposal
  pipeline's `base_content_hash=""` matches it), while whitespace-only
  stays refused and `candidate_graph_hash` stays non-blank. The SQLite twin
  round-trips the empty baseline through a reopened database (verified; the
  conformance suite has no blank-baseline case to update).
- Test-local `_AuthoringDurableStore` completes `InMemoryDurableRunStore`
  with `list_due` (returning `[]` — the true answer for records admitted
  with `resume_at=None`), because the reference store predates the
  protocol's #1098 timed-continuation scan; this keeps the service wired
  to the canonical `DurableRunStore` protocol rather than a private slice.

Source: `packages/maistro-core/src/maistro/agent_session/authoring.py`
(GraphPlanner Protocol, GraphAuthoringService, typed refusals); the module
is intentionally not re-exported from `agent_session/__init__` — the parent
session owns that export.
