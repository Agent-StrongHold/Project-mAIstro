---
inventory-delta:
  packages/maistro-core/tests: +15
  packages/maistro-server/tests: +31
---

# maistro-server HITL answer door (#2926)

`packages/maistro-core/tests/graph/durable_runs/test_hitl_paused_index.py` adds
fifteen tests: a pending scan pages past a continuation whose timestamp differs
from the spine Run, an orphaned continuation does not hide the Workspace pause
behind it, an undated pause stays ahead of a later dated pause on each
continuation backend, an undated orphan does not stall that scan, a
continuation that vanishes before assembly contributes no pause, the pause
index pages past an undated row, and a status listing still returns an
undated continuation beside a dated one.

`packages/maistro-server/tests/api/test_hitl_answer_door.py` adds 28 tests.
`packages/maistro-server/tests/api/test_hitl_effect_consumption.py` adds 3 tests:
an approved self-repair pause survives a SQLite restart and a PostgreSQL
restart, the HITL door queues the answer, and canonical recovery consumes the
effect once through the reconstructible node. A denied answer fails the Run
and makes no host call.
They pin the unconfigured 503, Workspace-scoped pending discovery, the shared
404 for missing and foreign Runs, an ordinary answer that queues the paused
node, refusal of a reserved `_pause` key and of an injection answer, a second
answer conflict, strict capability-approval fields, resolve-before-queue,
a stale receipt, a member who cannot resolve an approval, a contrary durable
decision, inspection of one pause, the approval receipt on that inspection,
a bound reviewer hidden from both inspection and the pending list, a missing
ApprovalStore,
a missing approval receipt, a mismatched effect key, denial, an answer to a
node that is not waiting, a missing durable store, an approval answer with no
expected receipt, an ApprovalStore outage, an approval pause that carries no
optional effect fields, a retry that finishes a pause left after the same
approval decision, the shipped app mounting the door, and a capability-approval
pause that survives a SQLite restart and a PostgreSQL restart and is then
consumed once.

No tests were removed and no skips were added.
