---
inventory-delta:
  packages/maistro-server/tests: +14
---
# cursor-workspace-containers-api-8551-50c5

Adds 14 `maistro-server` tests for host container administration:
admin list, inspect, start, stop, restart, logs, and delete; non-admin
and missing-auth refusals; an invalid container id that never reaches
the runtime; a missing socket; unimplemented build and suggest; a daemon
failure; Docker log-frame decoding; the Unix-socket client; an absent
socket path; container mapping from inspect and stats payloads; stopped
and malformed stats; a truncated log frame; and refused Engine payloads.
