# Workshop Agent authority: implementation contract

**Status:** design for #2882; the grant store, credential authentication and
transactional admission described here are not implemented. The existing
`wa_` namespace guards alone are not an admission security boundary.

## Identity and delegation

A Workshop Agent authenticates as itself, not with its user's session and not
as the task-service principal. A user delegates a subset of their authority to
an Agent; an Agent may delegate a subset of its own authority to a subagent.
The Run actor is the specific authenticated Agent or subagent. Its recorded
chain runs from the user root through each delegating Agent to the actor.
Each link must be live when authority is exercised; revoking an ancestor makes
its descendants unusable, without rewriting already-recorded Run actors.

A grant records its server-minted grant ID and `wa_<uuid4>` Agent principal
ID, Workspace, authority, delegator, public credential key, granted and
revoked timestamps, and provenance. Authority is a map from Project IDs to
sets of capability strings. Root delegation is bounded by the user's resolved
Project `delegable_grants`, including inherited grants and inherited denies:
denies win. A sub-grant is bounded by the parent grant's authority. Every
Project in the requested authority must be in the grant's Workspace.
Private key material is returned once to the Agent runtime and is never
stored in the grant. A grant reference or an actor string is not a credential.

## Authentication and proof

An Agent proves possession of its own Ed25519 private key. The server verifies
against the public key in the live grant. The signed request proof contains
`method`, `path`, `body_sha256`, `issued_at`, and `nonce`. Verification must
bind every field, reject stale proofs and reject replayed nonces. Request
proofs need a dedicated canonicalization function: `canonical_audit_bytes`
deliberately excludes audit timestamps and must not be reused for request
proofs. The JWT user path and bare-string Run admission reject `wa_` IDs;
only an authenticated Agent proof can establish an Agent identity.

## Transaction boundary and threat model

In-process code is trusted; authenticated identity, durable grant resolution,
and the write transaction are the security boundary. Admission re-resolves
the Agent's grant and walks the complete chain inside the Run insertion
transaction, checks every link and requested authority, then records the
actor, kind and ordered chain. A cached or prebuilt candidate does not prove
current authority. Delegation creation must similarly check attenuation on the
write transaction; locking existing membership rows alone cannot serialize a
concurrent first membership containing a deny. PostgreSQL Project membership
writers and grant creation therefore need a shared Workspace serialization
lock, including for initially absent rows. SQLite uses its existing immediate
write transaction. This locking and its real-PostgreSQL race tests remain to
be implemented and reviewed.

The grant row is Workspace-scoped authority, not audit history, and should be
deleted atomically with its Workspace. Persisted EventEnvelopes, implemented
separately, carry the historical delegation, revocation and admission evidence.
