---
inventory-delta:
  packages/maistro-server/tests: +11
---
# cursor-workspace-graph-authoring-8551-d2df

Workspace graph authoring in `tests/api/test_workspace_graphs_api.py` (+11):
the production mount, candidate create and member read, node and edge edits
that keep the prior version, owner activation and immutable delete, foreign
and missing refusals, bad edits plus missing stores, duplicate node ids, a
stale edit base, hook templates left on the hook path, a cleared entry
reference, and a whitespace activation reason.
