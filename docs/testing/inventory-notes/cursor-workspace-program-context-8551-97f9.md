---
inventory-delta:
  packages/maistro-server/tests: +17
---
# cursor-workspace-program-context-8551

Adds 17 `maistro-server` tests for the Workspace program interview: the
production app mounts the routes and does not mount the typo alias; startup
binds the program store; the store does not import `fcntl` at load; Windows
lock helpers use `msvcrt`; the neutral interview completes and pulse queues
nothing; guidance is kept and queues nothing; pulse before the interview
starts nothing; an incomplete brief cannot be drafted and a dropped brief is
gone; another member does not see this interview and an outsider gets 404;
an unknown brief script is missing; an unconfigured or unreadable store
answers 503; an unconfirmed write answers 503; a finished brief drafts with
no remaining question and a dropped brief reads as absent; malformed stores
answer 503; a write that does not read back fails closed; a store that
breaks after startup answers 503; and a saved record that fails validation
answers 503.
