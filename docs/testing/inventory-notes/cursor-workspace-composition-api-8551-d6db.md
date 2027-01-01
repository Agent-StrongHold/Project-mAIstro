---
inventory-delta:
  packages/maistro-server/tests: +12
---
# cursor-workspace-composition-api-8551-d6db

Adds 12 maistro-server tests for the Workspace composition door: a member
reads an empty Home layout and a contributor saves a registered widget, a
member cannot write, an unknown widget and a stale revision are refused, an
adaptive compose keeps a pinned instance, a malformed adaptive layout is
refused without storing it, a foreign Project stays missing, a duplicate
layout and a store failure are not stored, a sqlite layout survives
reopening, opening binds sqlite or postgres stores, the module imports when
aiosqlite is absent, the production app mounts the routes, and an unmapped
store error is not swallowed.
