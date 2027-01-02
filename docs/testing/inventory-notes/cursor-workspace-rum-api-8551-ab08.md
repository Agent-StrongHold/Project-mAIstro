---
inventory-delta:
  packages/maistro-server/tests: +2
---
# cursor-workspace-rum-api-8551-ab08

Adds 2 `maistro-server` tests for the production telemetry door: OpenAPI
declares the `RumBatchIn` request body, and the production middleware stack
refuses a body over 64 KiB without JSON-parsing it first.
