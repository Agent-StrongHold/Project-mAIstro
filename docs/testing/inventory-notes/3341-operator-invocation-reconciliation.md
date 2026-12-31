---
inventory-delta:
  packages/maistro-core/tests: +5
  packages/maistro-server/tests: +5
---
# 3341-operator-invocation-reconciliation

Scoped list, authorization, not-applied unblock with quota repair, applied
replay, and foreign-record hiding. The server cases cover owner list and
settlement, member refusal, missing evidence, a live-dispatch refusal, an
unconfigured service, and a foreign Invocation answering as missing.
