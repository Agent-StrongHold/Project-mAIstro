---
inventory-delta:
  packages/maistro-core/tests: +4
---
# 2724 A10: OIDC settings resolution off the RSI promotion surface

Adds 4 unit tests to `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py`
(`+4` in `packages/maistro-core/tests`).

## Why

`ExternalOidcProviderSettings.resolve()` previously lived on the settings model in
`packages/maistro-core/src/maistro/config/settings.py` and contained a function-body
`from maistro.interactions.oidc import ...`. Because `maistro.config.settings` sits
on the RSI promotion closure (`maistro_rsi.autorun -> maistro.config.settings`) and
`scripts/check-promotion-surface.py` audits every AST import (including lazy imports),
that edge pulled 20 unprotected `maistro.interactions.*` and `maistro.graph.*`
modules onto the promotion surface and failed the blocking `check-promotion-surface.py`
CI gate.

Moving resolution to `maistro.interactions.oidc.resolve_oidc_provider_settings` and
calling it from `maistro_server.main._compose_principal_verifier` removes the edge so
`scripts/check-promotion-surface.py` passes with 0 gaps. The 4 new tests cover:

- Google preset resolution (including `require_email_verified`/`step_up_amr`) and
  missing `client_id` refusal;
- Entra preset resolution and missing `tenant_id`/`client_id` refusals;
- Explicit issuer/audience/jwks_url resolution and incomplete-config refusal;
- AST-level regression pin proving `maistro.config.settings` does not import
  `maistro.interactions.*`.
