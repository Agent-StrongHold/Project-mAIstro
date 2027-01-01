---
inventory-delta:
  packages/maistro-server/tests: +10
---
# cursor-workspace-work-item-drafts-8551

Adds 10 `maistro-server` tests for Workspace work-item drafts: the production
app mounts the routes; the store does not import `fcntl` at load; Windows lock
helpers use `msvcrt`; clarify and confirm write one backlog item and a second
confirm returns the same item; confirm before ready is refused and a member
cannot confirm; an outsider and another member's draft both look missing;
patch, discard, and list hide a cancelled draft; an unconfigured or unreadable
store answers 503; an unconfirmed write answers 503; and a confirmed draft
cannot be edited or discarded.
