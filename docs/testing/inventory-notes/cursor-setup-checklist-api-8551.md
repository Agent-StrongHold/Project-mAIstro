---
inventory-delta:
  packages/maistro-server/tests: +22
---
# cursor-setup-checklist-api-8551

Adds 22 `maistro-server` tests for the setup checklist door: a fresh caller
sees the replacement setup steps; completed steps drop out from live state;
a configured gateway completes the provider step; dismiss and undismiss;
an expired dismissal returns; unknown items and missing auth are refused;
another user's dismissal stays isolated; a completed item clears a stale
dismissal; an unconfirmed write returns 503; unreadable and unconfigured
stores answer 503; decode refuses malformed records; naive stamps and
partial expiry stay per item; persist refuses a missing record and a
mismatched read-back; lock and expiry write failures answer 503; missing
model access still lists remaining steps; the runtime helpers bind and
release the door; absent settings bind the door without claiming a gateway; absent settings leave an available model-access store unattached;
lifespan releases the door; the module loads without importing `fcntl`;
the Windows lock helpers call `msvcrt`; and the production app mounts the
routes.
