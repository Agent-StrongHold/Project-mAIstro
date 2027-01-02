---
inventory-delta:
  packages/maistro-server/tests: +6
---
# cursor-workspace-install-session-8551-54a1

Adds 6 `maistro-server` tests for the install-session door: an administrator
reads defaults and merges partial answers; an unknown key is refused by name;
a secret key is refused; a non-admin cannot merge and a missing credential is
refused; a missing bootstrap package answers 503; and a non-object bootstrap
payload answers 503.
