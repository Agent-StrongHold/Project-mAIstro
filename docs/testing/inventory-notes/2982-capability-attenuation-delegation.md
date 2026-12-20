---
inventory-delta:
  packages/maistro-core/tests: +21
---
# 2982-capability-attenuation-delegation

Added `packages/maistro-core/tests/security/test_delegation_attenuation.py`
(+21 tests, 0 removed) covering issue #2982 (epic #906 slice
`capability-attenuation-delegation`):

- Wrapper-not-fork: protocol conformance over any seam-conforming authority
  (including a bare stub, no shipped internals), and the shipped
  `DelegationGrant`/`DelegationRequest` field shapes unchanged.
- No second authorization path: exactly one consultation of the wrapped
  authority per decision; inner refusals pass through verbatim; allowed
  decisions travel unchanged with grant_ref/expiry/granted_by/provenance.
- Escalation refusal (negative tests): caller holding `read_file` cannot
  delegate `write_file` (unit seam, durable async authority under
  `Sentinel.authorize_delegation`, in-process `Agent._delegate`, and the
  remote `A2ABroker` path); escalation refuses rather than silently narrowing;
  unresolvable caller envelope refuses fail-closed.
- Legitimate-delegation survival with attenuation enabled: in-process
  `Agent.handle` delegation carries the same effective subset and grant
  evidence as the shipped baseline; targets advertising more than the grant
  still delegate (no false positive); the caller envelope resolves from the
  shipped fail-closed permission table.
