---
inventory-delta:
  packages/maistro-server/tests: +10
---
# cursor-workspace-composition-api-8551-d6db

Adds 10 maistro-server tests for the Workspace composition door: a member
reads an empty Home layout and a contributor saves a registered widget, a
member cannot write, an unknown widget and a stale revision are refused, an
adaptive compose keeps a pinned instance, a foreign Project stays missing,
a duplicate layout and a store failure are not stored, a sqlite layout
survives reopening, opening binds sqlite or postgres stores, the production
app mounts the routes, and an unmapped store error is not swallowed.
