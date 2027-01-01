---
inventory-delta:
  packages/maistro-server/tests: +19
---
# cursor-workspace-branding-api-8551-21d6

Adds 19 `maistro-server` tests for Workspace branding: the production app mounts
the routes; the store does not import `fcntl` at load; Windows lock helpers use
`msvcrt`; an undeclared Workspace resolves the standard policy; an owner
declaration returns the resolved white-label policy and the store keeps it; a
standard alias is refused and the previous policy remains; a member cannot
declare branding; an outsider is missing; an unconfigured, unreadable,
post-startup, or malformed store answers 503; a null declaration map resolves
to standard; a stored invalid declaration resolves to standard; a write that
does not read back answers 503; a lock path that cannot be opened answers 503;
and startup binds the branding store.
