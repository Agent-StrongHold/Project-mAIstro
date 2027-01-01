---
inventory-delta:
  packages/maistro-server/tests: +25
---
# cursor-workspace-missions-api-8551-6044

Adds 25 `maistro-server` tests for the Workspace mission queue: the production
app mounts the routes and does not add a `/v1/tasks` mission path; the store
does not import `fcntl` at load; Windows lock helpers use `msvcrt`; create
admits a Run and uses that Run id; a omitted priority stays medium; steps come
from NodeRuns and name no agent; a status write is refused; guidance is kept
and starts no work; clear and delete hide a terminal Run and leave it
readable; a clear status filter leaves a non-matching Run; an outsider, a
missing id, and a Run from another Workspace are missing; a member sees the
queue; a bad priority and blank guidance are refused; an unconfigured,
unreadable, post-startup, malformed, or unlockable store answers 503; missing
Run wiring answers 503; a write that does not read back fails closed; startup
binds the mission store; and a Run created in another Workspace is not listed.
