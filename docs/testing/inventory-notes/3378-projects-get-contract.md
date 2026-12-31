---
inventory-delta:
  packages/maistro-core/tests: +4
  packages/maistro-server/tests: +8
---
# 3378-projects-get-contract

`projects.get` is checked in process, through the existing REST read, and over
the operations WebSocket. The cases cover a successful read, a foreign caller,
a blank id, an unknown version, an idempotency key reused with a different
payload, a missing Project, a Project from another Workspace, a socket with no
principal, a socket with no stores, a call that is not an object, a
membership lost while the socket stays open, and two sockets that keep
their own answers.
