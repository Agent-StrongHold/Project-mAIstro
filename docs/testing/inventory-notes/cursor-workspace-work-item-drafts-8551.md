---
inventory-delta:
  packages/maistro-server/tests: +22
---
# cursor-workspace-work-item-drafts-8551

Adds 22 `maistro-server` tests for Workspace work-item drafts: the production
app mounts the routes; startup binds the draft store; the store does not import
`fcntl` at load; Windows lock helpers use `msvcrt`; clarify and confirm write
one backlog item and a second confirm returns the same item; confirm reuses a
backlog item that already exists; confirm before ready is refused and a member
cannot confirm; an outsider and another member's draft both look missing;
patch, discard, and list hide a cancelled draft; a partial patch stays open;
title and description ready a draft without a tracker key; clearing a required
field reopens the draft; confirm keeps the draft priority; a draft being
confirmed cannot be edited or discarded; an unconfigured, unreadable, or
non-object store answers 503; a store that breaks after startup answers 503; a
missing backlog or project store answers 503; an unconfirmed write answers 503;
a posted draft whose backlog item is gone answers 503; and a confirmed draft
cannot be edited or discarded; and a saved draft that fails validation
answers 503.
