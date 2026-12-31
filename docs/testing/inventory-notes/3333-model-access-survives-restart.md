---
inventory-delta:
  packages/maistro-server/tests: +1
---
# 3333-model-access-survives-restart

Added one server test: a fresh start creates no boot model Binding, a granted
Workspace model access survives a restart, and revoking that grant stays in
effect after the next restart.
