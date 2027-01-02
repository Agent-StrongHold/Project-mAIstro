---
inventory-delta:
  packages/maistro-core/tests: +17
  packages/maistro-server/tests: +9
---
# Chat tool selection before credential lookup

Eight core cases cover unknown, removed, handler-less, denied, memory-only,
approved workflow, Jira aliases, and a supported call that reads only its own
credential scope. Five further core cases cover spec validation, alias cycles,
the default credential resolver, malformed tool-call payloads, and argument
parsing. Four core cases call the container dispatch boundary for a plain
answer, a missing auth context, a repaired argument set, and a Sentinel
refusal. The existing conduit response-shape test now also carries model
tool calls onto the OpenAI-shaped response. Six server cases drive the same refusals and the Jira alias
through `POST /v1/chat/completions`. Three further server cases cover a
Sentinel denial, a screened tool result, and a handler failure that closes
the Run.
