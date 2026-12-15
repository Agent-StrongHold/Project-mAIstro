---
inventory-delta:
  packages/hive-conductor/backend/tests: +15
---

# knowledge-folders-d2

## What moved

`packages/hive-conductor/backend/tests/test_knowledge_folders.py`, a new file
with 15 tests (no parametrization): Workspace authorization (anonymous,
non-member, viewer), folder and item lifecycle, server-stamped provenance,
input bounds, Warden refusal (stubbed and real), the `save_to_folder` agent
tool's mutate gating, goal <-> folder reference links, "create goal from
folder" through the brief interview and its commit-time link, and pinning a
folder on Home as a `knowledge-folder` composition widget, and the authorization carve-out staying inside the `knowledge/` sub-tree.

## Why

Knowledge folders (concept decision D2): a Workspace-scoped canonical
resource in hive-conductor for saved sources with provenance.
