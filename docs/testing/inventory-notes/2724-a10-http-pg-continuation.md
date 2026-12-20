---
inventory-delta:
  packages/maistro-server/tests: +2
---
# #2724: HTTP to canonical PostgreSQL continuation

Adds two parameters (`answer`, `cancel`) in
`packages/maistro-server/tests/api/test_pg_external_continuation_2724.py`.

Both park a real graph using canonical PostgreSQL Run/NodeRun/Attempt and
continuation stores, require a three-hop independent branch to finish before
the human answers, close the original pool, and reconstruct the shipped
`_compose_interaction_gateway` with a new pool. The shipped HTTP router must
reveal without mutating either authority. Answering must queue the same Run,
persist exactly one audit row and the canonical answer, refuse replay, and
complete through the ordinary recovery tick without replaying siblings.
Cancellation through the canonical verb must make HTTP settlement refuse,
persist no audit row or answer, and remain unrecoverable. A third pool reads
the committed result and drives recovery.

Evidence boundary: the external principal verifier is deterministic test
composition, not Entra/Google. This does not prove provider UAT, email delivery,
a full process restart, member invite creation, or a shipped OIDC consumer.
PG legs skip locally without a DSN but fail when `MAISTRO_REQUIRE_PG_LEGS`
promises a server. Each case provisions a unique Workspace to avoid deleting
other suites' durable records; use a migrated scratch database.
