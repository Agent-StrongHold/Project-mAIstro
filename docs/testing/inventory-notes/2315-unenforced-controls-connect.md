---
inventory-delta:
  packages/maistro-core/tests: +6
  packages/maistro-server/tests: +12
---
# #2315 — security-unenforced-controls partial CONNECT

Guardrail on Agent tool path (+5, including Codex per-execution / post-block
latch coverage) and park pin (+1); maistro-server admin strike recovery
reader (+12: the original +3 admin auth/read cases, plus the diff-coverage
repair that exercises every uncovered branch — no-container 503, absent-record
projection, enable/remove dispatch with and without a body, service denial
mapped to 403, and unauthenticated 401 on all three operations).
