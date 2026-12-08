---
inventory-delta:
  packages/maistro-core/tests/interactions/: +28
  packages/maistro-server/tests/api/: +16
---
# 2719 — External interaction gateway: scoped non-member access

Tests for the external interaction gateway (issue #2719), which exposes
minimal interaction-specific API/session for non-members. No global
listing or general workspace authorization; validates invitation, external
identity, policy and exact payload before reveal and settlement.

**Core gateway tests** (`packages/maistro-core/tests/interactions/test_gateway_2719.py`):
28 async tests covering:
- AC-1: Authorized non-member sees only assigned interaction (resolve, listing scope, no membership)
- AC-2: Forged, forwarded, cross-tenant, revoked or expired links fail closed (uniform error messages, no existence oracle)
- Settlement: token+payload validation, token hash storage, multi-use invites, interaction_id binding
- Token security: high entropy, uniqueness, URL-safe encoding

**Server API tests** (`packages/maistro-server/tests/api/test_interactions_gateway_2719.py`):
16 tests covering:
- AC-3: CSRF defense on external state-changing operations (X-External-Request header required for settle)
- Rate limiting integration via the canonical middleware
- Token leakage prevention (token never in response bodies)
- Uniform error responses (forged, wrong identity, expired, revoked all return 404)
- Workspace-scoped member operations (list invites)
- Gateway-not-configured returns 503
