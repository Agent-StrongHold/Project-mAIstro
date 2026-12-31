---
inventory-delta:
  packages/maistro-core/tests: +5
  packages/maistro-server/tests: +11
---
# 3378-projects-get-contract

`projects.get` is checked in process, through the existing REST read, and over
the operations WebSocket. The cases cover a successful read, a foreign caller,
a blank id, an unknown version, an idempotency key reused with a different
payload, a missing Project, a Project from another Workspace, a socket with no
principal, a socket with no stores, a call that is not an object, a
membership lost while the socket stays open, two sockets that keep
their own answers, reconnect from a cursor, a reconnect after
membership loss, and a reconnect that replays a refused call. The core cases also recheck membership on an
idempotent replay.
