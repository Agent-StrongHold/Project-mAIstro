---
inventory-delta:
  packages/maistro-core/tests: +6
---
# 2724 canonical settlement continuation tests

Adds `packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py`
(+6 nodes in `packages/maistro-core/tests`).

## What this covers

`packages/maistro-core/src/maistro/interactions/canonical_settlement.py`
(`ExternalCanonicalSettlement`) forwards a validated external settlement to the
canonical durable store, so the waiting NodeRun an invite was minted for
actually resumes. The gateway composes it optionally
(`ExternalInteractionGateway(store, canonical=...)`) and calls it *before*
writing the settlement row, so a canonical refusal leaves no phantom settlement
behind. Pinned:

- `test_external_settlement_answers_the_waiting_noderun` — the positive vector:
  the settled invite's answer reaches `hitl_answers` through the canonical
  `settle_interaction` → `submit_hitl_answer` door and the Run queues for the
  ordinary recovery contract (the regression it names is structural: before the
  adapter existed the gateway had no `canonical` argument at all, so settlement
  stopped at `record_settlement` — the old behavior is pinned deliberately by
  `test_uncomposed_gateway_still_records_only`).
- Fail-closed refusals, each asserting no settlement row and an untouched
  pause: unknown/malformed interaction bindings, elapsed deadline, foreign
  Workspace, and a resolution the pause's own schema does not accept.

## Honest scope

These run against the in-memory reference durable store and invite store — the
same reference the shipped server composes without a database. They pin the
forwarding contract and its refusals; they are not real-PG, restart,
cross-replica, or provider certification evidence (that lives at
`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`,
`packages/maistro-core/tests/interactions/test_pg_invite_store.py`, and the
certification harness).
