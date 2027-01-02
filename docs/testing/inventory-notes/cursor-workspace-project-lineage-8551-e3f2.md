---
inventory-delta:
  packages/maistro-server/tests: +2
---
# cursor-workspace-project-lineage-8551-e3f2

Adds 2 `maistro-server` tests for Project lineage: an unknown, foreign, or
outside Project id stays missing, and a membership revoked between the Project
check and the lineage read is a 404 rather than a 500. The existing tree test
also asserts the root-first lineage of a nested Project, and the production
mount test asserts the lineage path. Those assertions do not add collected
tests.
