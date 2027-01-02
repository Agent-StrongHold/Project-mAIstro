---
inventory-delta:
  packages/maistro-core/tests: +1
  packages/maistro-server/tests: +4
---

# Run inspection covers the PostgreSQL list and the subscribe branches (#1036)

`PgInvocationStore.list_for_run` had no server-free caller, so the diff
coverage gate scored the new query at 33 percent. The fake-pool suite now
lists one Run's Invocations in creation order and returns an empty list for
a missing Run.

The subscribe route left one outcome of several branches untested: a missing
Invocation store, a refused socket, an unchanged snapshot, a client frame,
and a boundary that disappears while the stream is open. Those cases are
covered here.

No tests were removed and no skips were added.
