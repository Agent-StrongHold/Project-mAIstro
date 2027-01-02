---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +12
  packages/maistro-server/tests: +12
---
# 3338-forked-run-execution

Fork execution, crash rebuild, Container ownership, and the maistro-server
tick that runs the fork consumer. One Hive recovery case covers a full legacy
scan that leaves no remaining budget for the fork scan. One core case keeps a
child whose continuation write collided after recovery stored it. Two core
cases cover the due-fork consumer: a missing store or empty budget is a
no-op, and a canonical fork wait is resumed while a Hive fork is left alone.
One server case resumes due fork waits on the same tick.
