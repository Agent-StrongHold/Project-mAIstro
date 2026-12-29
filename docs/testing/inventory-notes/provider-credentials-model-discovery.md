---
inventory-delta:
  packages/maistro-core/tests: +10
  packages/maistro-server/tests: +3
---
# provider-credentials-model-discovery

Tests for Workspace provider keys and live model discovery (ADR-122926-4d81):
gateway catalog parsing in `tests/capabilities/test_gateway_model_discovery.py`,
connection storage and chat spend in `tests/capabilities/test_provider_connection.py`,
and the server authorization surface in `tests/api/test_provider_connection_api.py`.
