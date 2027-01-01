---
inventory-delta:
  packages/maistro-server/tests: +6
---
# cursor-workspace-backlog-verbs-8551-a99f

Six maistro-server cases cover Workspace backlog reorder, block with a
required reason, unblock back to the prior status, decompose into child items,
refusal when the history store is absent, hiding those verbs for a foreign
item, and the stale, re-block, and claimed-item refusals on those writes.
