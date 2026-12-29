---
inventory-delta:
  packages/maistro-core/tests: +30
  packages/maistro-server/tests: +2
---

# Signed Workshop Agent delegation hardening (ADR-121426-c8e1)

- `tests/workspaces/test_workshop_agent_capability.py` (+12): grant binding,
  child expiry attenuation, request-bound possession, and recorded-chain checks.
- `tests/workspaces/test_workshop_agent_delegation.py` (+18): regrant, single-use
  proofs, spent-proof pruning, recorded-chain expiry and Workspace Agent
  ownership on three backends, late foreign-key repair, and DSN validation.
- `tests/api/test_workshop_agent_grants_api.py` (+2): caller-chosen agent ids
  are rejected and store validation refusals answer 400.
