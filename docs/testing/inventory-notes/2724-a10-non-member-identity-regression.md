---
inventory-delta:
  tests/: +5
---

# #2724: non-member access is not federated identity verification

Five parameterized regression cases extend
`tests/test_external_interaction_certification.py`. Each reads one of the actual
production files the preflight cited for A2 at `361c12e9e4`: the interactions
package initializer, gateway, model, HTTP router and server composition.

All five failed before removing the generic `non-member` detector. The gateway
accepts an `X-External-Identity` string, not verified Entra/Google evidence. These
files must not land A2 or unlock AC1/AC2 merely by describing non-member access.
Existing synthetic typed-principal and complete-product positive cases remain.

These are certification-tool regressions, not provider or real-PG lifecycle
certification. No tests are removed; no inventory baseline or quality ledger is
edited.
