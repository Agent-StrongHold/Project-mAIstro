---
inventory-delta:
  packages/maistro-core/tests: +31
  packages/maistro-server/tests: +1
---

# Signed Workshop Agent capability chain over delegated admission (#2882, ADR-121426-c8e1 s1-2)

`tests/workspaces/test_workshop_agent_capability.py` (new, 23 tests) exercises
the pure verifier of `maistro.workspaces.agent_delegation.capability`
independently of the Run seam: single- and two-link chains walk to trusted
user roots; untrusted roots, broken/tampered signatures, expired links (root
and child), root links exceeding the seam's delegable authority, child links
exceeding their parent, strict-subset attenuation, continuity breaks, foreign
Workspace bindings, terminal-principal mismatches, malformed keys and empty
capability sets are each refused. Possession proofs verify only for the exact
action/Workspace/Project/agent/Run they were signed over, by the terminal
key, within the freshness window — stale, future-dated, cross-action,
cross-Run and wrong-key proofs are refused. Provenance records public
identity only (never a signature); the possession message is pinned
byte-exact; conductor-seed roots are deterministic per path; the in-memory
resolver resolves only registered roots. A fixture guard keeps the synthetic
`NOW` far from the wall clock.

`tests/workspaces/test_workshop_agent_delegation.py` (+8 new, existing legs
adapted) extends the three-backend conformance suite (memory/SQLite/Postgres)
with `TestSignedCapabilityChain`: live grant without a proof refuses with zero
Runs; no trusted resolver (the production wiring state) fails closed; an
unregistered-root chain refuses; expired chains, over-broad caps, foreign
Workspace/principal chains, and stale/future possession refuse; manual actors
are the unchanged control group. The conformance, revocation and quiet-store
legs now mint proofs from canonical custody — user roots derived from a
conductor seed on `m/44'/9000'/<index>'`, agent keys held by the agents — and
assert the Run records the chain's public identity (no signature). The
revocation test adds: a proof bound to another Run cannot resume; the
scheduler's proofless due-resume fails closed even under a live grant;
post-revocation resumption refuses with a fresh valid proof too; the durable
walker's internal due-continuation re-dispatch carries the threaded proof.
The pre-existing `InMemoryDurableRunStore` protocol findings (BaseNode type
bounds, `list_due`) pre-date this note and remain with their owning lanes.

`tests/api/test_workshop_agent_grants_api.py` (1 modified) keeps the full
HTTP grant round trip green and adds the seam's new contract: a live grant
made over HTTP admits as the agent only with the authenticated chain —
without it, admission and post-revocation resumption (with or without a fresh
proof) refuse, and the recorded chain carries no signature.

No skips were added; the PostgreSQL legs keep the existing env-gated skip.
