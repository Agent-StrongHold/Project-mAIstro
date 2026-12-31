---
inventory-delta:
  packages/maistro-core/tests: +17
  packages/maistro-server/tests: +25
---
# 3378-projects-get-contract

`projects.get` is checked in process, through the existing REST read, and over
the operations WebSocket. The cases cover a successful read, a foreign caller,
a blank id, an unknown version, an idempotency key reused with a different
payload, a missing Project, a Project from another Workspace, a socket with no
principal, a socket with no stores, a call that is not an object, a
membership lost while the socket stays open, two sockets that keep
their own answers, reconnect from a cursor, a reconnect after
membership loss, a reconnect that replays a refused call, and a
socket call that exceeds the principal rate budget. The core cases
also recheck membership on an idempotent replay and keep the
idempotency record bounded. `projects.children` is checked on the
same three transports, including a caller outside the Workspace.
`projects.root` is checked the same way. The core cases also list
children, read the root, refuse a blank Workspace id, refuse a
missing principal, and hide a store refusal. Membership listing
requires the Workspace owner, refuses a contributor, and hides an
outsider and a store refusal. `workspaces.get` returns the
Workspace to a member, hides it from an outsider, and hides a
store refusal. A Project operation with no Project store returns
503. `workspaces.list` returns only the caller's Workspaces
and refuses a missing principal. The REST list returns the
operation's refusal. `workspaces.members` lists memberships for
a member and hides the Workspace from an outsider and a store
refusal.
