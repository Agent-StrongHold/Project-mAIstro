---
inventory-delta:
  packages/maistro-core/tests: +15
  packages/maistro-server/tests: +3
---
# #2724: the durable (PostgreSQL) external-interaction invite store

`main.py` composed only the process-local `InMemoryInteractionInviteStore`,
so an outstanding invite token lived in one process: a restart or a second
replica answered it with the same uniform 404 a forgery gets. That closes
`TestInviteReconstructionBoundary`'s loss and the cross-replica half of the
race requirement, at the seam the shipped wiring names (`InteractionInviteStore`
— "a PostgreSQL implementation plugs into without touching a single route").

What landed:

- `maistro.interactions.pg_store.PgInteractionInviteStore` — the protocol's
  anticipated persistence backend. `record_use` is one conditional UPDATE
  (`status='active' AND uses < max_uses`), exactly the protocol's
  "conditional update or row lock"; `mark_settled` never overwrites a closed
  status; `create` turns a duplicate id or token collision into
  `InteractionInviteStoreError`. JSON columns follow the repository
  convention (`$n::text::jsonb` on write, defensive decode on read).
- Alembic revision `077` (`interaction_invites`, `interaction_settlements`),
  registered in `tests/migrations/test_migration_chain.py`'s spelled-out
  `EXPECTED_TABLES` and verified by the chain test's real-PG
  upgrade/downgrade cycle.
- `main.py` composes the durable store whenever the canonical spine has a
  pool (`_compose_interaction_gateway`); pool-less processes keep the
  reference implementation, unchanged in scope from #2719.

New tests, 18 collected node IDs:

- `packages/maistro-core/tests/interactions/test_pg_invite_store.py` (+15):
  real-PG store-seam evidence — restart reconstruction on a fresh pool (the
  restarted-process shape), settlement audit readable after reconstruction,
  two-replica concurrent settlement of a one-use invite (exactly one winner,
  uniform not-found loser, one audit row), four-way race on a three-use
  invite (never a fourth use), revocation winning over a late
  `mark_settled`, revoked/exhausted consumption refusals without mutation,
  closed-status rows still resolvable (no existence-oracle difference),
  wrong-identity message parity with an unknown token, workspace-scoped
  listing, not-found on unknown ids everywhere, and duplicate-id/token
  collision refusals. Skips without `MAISTRO_TEST_PG_DSN`; errors under
  `MAISTRO_REQUIRE_PG_LEGS` with no DSN (the convention
  `test_pg_external_settlement_replicas` established), so the leg cannot be
  silently banked unexecuted.
- `packages/maistro-server/tests/api/test_interaction_invite_store_composition.py`
  (+3): the startup composition asserts which store a deployment gets —
  durable over a pool, reference without one — so the wiring choice itself
  is pinned, not just the stores' behavior.

Evidence boundary: this is store-seam and composition evidence only. Not
claimed: the identity-header door now verifies an OIDC principal (A2/A6,
#2706/#2719 — the self-asserted `X-External-Identity` impersonation strict
xfails still fail under `--runxfail`), the gateway settles through the
canonical `DurableRunStore.submit_hitl_answer` continuation (A8 #2721), and
multi-hop independent branch progress (A8 #2721). The certification ledger's
waiting_on rows and the strict xfails remain the honest record of those.

Validation at this head: the new module **15 passed** against real
PostgreSQL (DSN on the migrated test server, alembic at 077), **15 skipped**
without a DSN, **15 errors** under `MAISTRO_REQUIRE_PG_LEGS` without one;
core interactions 64 passed; server gateway + import surface 32 passed;
production vectors 49 passed / 3 xfailed (unchanged, as intended);
`tests/migrations/test_migration_chain.py` 18 passed on real PG with 077
registered. Ruff check/format clean on all touched files; mypy reports only
the pre-existing import-stub gaps in untouched files.
