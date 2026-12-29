---
inventory-delta:
  packages/maistro-core/tests: +17
  packages/maistro-server/tests: +3
---
# 3332-workspace-model-access

Tests for Workspace model access (ADR-122926-d90d): grants, limits, revocation and
restart persistence in `tests/capabilities/test_model_access.py`, PostgreSQL scope
listing in `tests/capabilities/test_backend_effect_context.py`, and the server flow
and authorization in `tests/api/test_model_access_api.py`.
