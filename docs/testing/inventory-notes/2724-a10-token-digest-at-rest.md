---
inventory-delta:
  packages/maistro-core/tests: +2
---

# #2724: digest-at-rest for the durable external-interaction invite store

The verifier round at 09caafafee (job 07cd137858404f0c84c91e2e3e7bd815) executed
`scripts/check-credential-authority.py`'s `is_credential_surface()` against
`packages/maistro-core/src/maistro/interactions/pg_store.py` (returned `False`)
while alembic 077 persisted `interaction_invites.token TEXT NOT NULL` with a
unique index — a live one-time bearer credential at rest, diverging from the
sibling A4 door (`packages/hive-conductor/backend/services/interaction_invitations.py`)
that stores only a SHA-256 digest. The same divergence was recorded in
`docs/testing/issue-2724-certification-evidence.json`'s DOD waiting-on note.

What landed:

- Alembic 077 (branch-owned, unmerged) now persists `token_hash TEXT NOT NULL`
  with the unique index on `token_hash` (`idx_interaction_invites_token` keeps
  its name so the collision-refusal branch in `PgInteractionInviteStore.create`
  is unchanged). The raw credential has no column at all.
- `maistro.interactions.store.token_digest` — the one SHA-256 definition every
  persisted token value shares; `ExternalInteractionGateway` stamps settlement
  audit rows with it (the local `gateway._token_hash` duplicate is gone).
- `PgInteractionInviteStore` stores the digest, resolves `get_by_token` against
  it, and read-back rows carry `token=""` (the credential exists only in the
  minting response the member delivers). The in-memory reference is unchanged:
  it holds the raw value in process memory only, which the protocol docstring
  now scopes explicitly.
- Raw-token resolution, mint-once delivery, collision refusal, restart
  reconstruction and the cross-replica race are unchanged; the existing 15
  store-seam nodes still pass against the digest schema.

New tests, 2 collected node IDs, both on real PostgreSQL
(`packages/maistro-core/tests/interactions/test_pg_invite_store.py`, +2):

- `TestTokenDigestAtRest::test_committed_invite_row_persists_only_the_token_digest` —
  anti-vacuity is structural: `information_schema` must show no `token` column,
  the committed row's `token_hash` must equal `token_digest(raw)`, the whole
  row must not contain the raw value anywhere, read-back `token` is empty, and
  the holder's raw token still resolves and settles. Against the
  raw-token-at-rest shape this fails at the schema assertion; against a renamed
  column it fails on `token_hash`.
- `TestTokenDigestAtRest::test_settlement_audit_and_invite_row_share_one_digest` —
  invite rows and settlement audit rows must hash with the same convention, so
  a correlate-then-audit query cannot miss rows written by the other writer.

Executed evidence: `uv run pytest packages/maistro-core/tests/interactions -q`
with `MAISTRO_TEST_PG_DSN` on a database migrated 075 → 077 with this revision
(17 passed, was 15). This closes the raw-token-at-rest half of the recorded
security-posture divergence; the token-in-query-parameter divergence (the A4
door refuses URL carriage, this door still takes `token` as a query parameter)
remains open and is recorded in the certification ledger.
