---
inventory-delta:
  packages/maistro-core/tests/workspaces: +6
  packages/maistro-server/tests/api: +6
---

# Workshop Agent grant store is wired, selected by backend, and composed into production admission

The composition claim the #2882 core contract could not prove about itself:
a durable grant authority nobody constructs is a library, not composition.
These twelve tests cover three claims:

* **Backend selection** — `wire_workshop_agent_grant_store` picks the durable
  SQLite twin over the pool the deployment already has, the PostgreSQL store
  over a pool whose database has not created `canonical_workshop_agent_grants`
  yet (wiring creates it, never a startup refusal; a supplied pool wins over a
  conn), and the in-memory reference only with the loud warning naming the
  durability cost. A persistence failure propagates — never a silent memory
  downgrade, because an authority that forgets its own revocations is worse
  than a loud startup failure. The `create_container` composition exposes the
  store the wiring selected.
* **Production seam injection** — the HTTP routes over
  `/{workspace_id}/workshop-agent-grants` drive the real store: owner-only
  grant/revoke with the store re-deciding ADMINISTER, 409 on a second active
  delegation, 400 for the task-service principal, and one uniform 404 for an
  absent and a revoked grant (no existence oracle).
* **The full authority round trip** — a grant made over HTTP admits a
  canonical Run through `RunStoreBoundary.create_run` **as the agent** (actor
  `agent-1`, initiating principal the human owner, immutable
  `workshop_agent_grant_id` provenance, admitted audit envelope), and a
  revocation made over HTTP refuses both further admission and resumption of
  the already-admitted Run while it stays readable. A boundary without a
  grant store (the pre-composition state) refuses delegated admission — fail
  closed, never admission by bare agent id.

All tests run against the real in-memory reference stores the conformance
suite (#2882) defines as the behavioral contract; no route is mocked. The
PostgreSQL and SQLite twins are proven by the pre-existing conformance suite
in the same package; the wiring tests here pin selection, not storage, so a
recording pool double answers only the bootstrap DDL path. No PG leg is
claimed as new coverage. This is groundwork: signed capability-chain
verification before unattended use is still required and untested here.
