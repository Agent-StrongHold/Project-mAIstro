---
inventory-delta:
  packages/maistro-core/tests: +8
  packages/maistro-server/tests: +9
---
# Chat tool selection before credential lookup

Eight core cases cover unknown, removed, handler-less, denied, memory-only,
approved workflow, Jira aliases, and a supported call that reads only its own
credential scope. Six server cases drive the same refusals and the Jira alias
through `POST /v1/chat/completions`. Three further server cases cover a
Sentinel denial, a screened tool result, and a handler failure that closes
the Run.
