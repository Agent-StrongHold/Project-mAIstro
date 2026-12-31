---
inventory-delta:
  packages/maistro-server/tests: +11
---
# cursor-setup-checklist-api-8551

Adds 11 `maistro-server` tests for the setup checklist door: a fresh caller
sees the replacement setup steps; completed steps drop out from live state;
a configured gateway completes the provider step; dismiss and undismiss;
an expired dismissal returns; unknown items and missing auth are refused;
another user's dismissal stays isolated; a completed item clears a stale
dismissal; an unconfirmed write returns 503; the runtime helpers bind and
release the door; and the production app mounts the routes.
