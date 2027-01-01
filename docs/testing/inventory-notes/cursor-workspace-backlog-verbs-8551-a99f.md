---
inventory-delta:
  packages/maistro-server/tests: +8
---
# cursor-workspace-backlog-verbs-8551-a99f

Eight maistro-server cases cover Workspace backlog reorder, block with a
required reason, unblock back to the prior status, decompose into child items
that keep the parent's scope, refusal when the history store is absent or a
history write fails, hiding those verbs for a foreign item, and the stale,
re-block, and claimed-item refusals on those writes.
