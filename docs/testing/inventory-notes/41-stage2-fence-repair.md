---
inventory-delta:
  packages/maistro-core/tests: +11
---
# 41 — stage-2 admission fence repair (M1-B1 behavioral stage)

Stage 2 of the M1-B1 coordination contract (`docs/coordination/41-draft.md`,
issue #41, residual #1845): the fence repair that carries the original claim
token and immutable replay generation through claim→bind/release and unknown
COMMIT. Stage 1 (41-stage1-classifier-read-wiring) threaded the identity
vocabulary and read-side classifier inertly; this change is the behavioral
one, and every interleaving test below failed against the unfixed base
before it was made to pass (red-before/green-after).

## What moved

- `packages/maistro-core/src/maistro/tasks/queue.py` — `_submit_idempotent`
  no longer discards the original `Claimed` token: the row the post-claim
  reread returns is verified against that token before it can reach the
  atomic round (an unbound foreign row is a successor's live claim — its
  stamps verify against themselves in the coordinator's fences, and a
  preparation failure would fence a release against them and delete the
  successor's claim). The legacy tier keeps its designed wait-out for begun
  rows (`begin` refuses a foreign token; the ambiguous window resolves by
  discovery) but refuses fresh unbound takeovers, which `begin` would
  otherwise let the caller adopt. The legacy call now always passes the
  caller's own token.
- `packages/maistro-core/src/maistro/tasks/pg_admission.py` — the
  ambiguous-COMMIT reread replays only the caller's *own* committed
  generation (`_own_committed_row`: token, fingerprint, request and the
  generation stamps must still be the ticket's; only the completion stamp is
  compared loosely). A bound row of a foreign or successor generation is
  never adopted — the connection error stands and the caller's fenced
  release stays honest.
- `packages/maistro-core/src/maistro/tasks/idempotency.py` — a lease
  takeover inside the unexpired 24-hour replay generation rotates the owner
  fence only, on every backend: the PG and SQLite `_take_over` statements
  keep the row's own created_at/expires_at/fingerprint/request (CASE on the
  window, falling to the row's columns) and re-stamp only past the window;
  the same branch governs `take_over_resolved` on all three tiers.

## Tests (11 new; two existing tests extended, one re-routed, all in
packages/maistro-core/tests)

- `tasks/test_pg_root_admission_coordinator.py`: an ambiguous COMMIT never
  replays a foreign fingerprint's binding nor a successor generation's;
  the fenced release refuses a lease-rotated successor.
- `tasks/test_admission_commit_atomicity.py`: a deterministic A/B interleave
  (B claims the row over through the store's own claim path between A's
  claim and A's reread, then dies mid-admission) — A never binds under B's
  claim and never releases it, including when its own preparation raises.
- `tasks/test_idempotency.py`: a short lease takeover keeps the fixed
  generation (in-memory); a genuinely expired window still opens a new
  generation; a resolved takeover keeps the original window. The
  superseded-before-begin winner-dies test now pins the fixed contract: the
  foreign pending row is refused, and the bounded re-claim's wait is what
  times out (the old route adopted the row's token and relied on a
  refusing `begin` stub).
- `tasks/test_idempotency_durable.py`: the same generation preservation at
  the SQLite file tier, and the takeover/resolved-takeover statements'
  CASE form pinned at the PG pool boundary.

Mutation-oracle evidence (each mutation reverted after the run): disabling
the queue's foreign-claim check fails both queue interleave tests; restoring
any-bound-row replay fails both ambiguous-COMMIT tests; re-stamping the
in-memory `_take_over`, the in-memory `take_over_resolved`, or the SQLite
statement fails each one's named test.

Net effect recorded in the front-matter delta above.
