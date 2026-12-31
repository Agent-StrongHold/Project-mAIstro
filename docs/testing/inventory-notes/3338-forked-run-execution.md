---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +9
  packages/maistro-server/tests: +11
---
# 3338-forked-run-execution

Fork execution, crash rebuild, Container ownership, and the maistro-server
tick that runs the fork consumer. One Hive recovery case covers a full legacy
scan that leaves no remaining budget for the fork scan.
