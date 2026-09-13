---
inventory-delta:
  packages/maistro-core/tests: +1
---

Issue #61 adds one test proving required canonical EventBus persistence fails closed before fan-out; existing composition tests also verify the Container's backend-selected EventStore reaches governed effect context and compatibility traffic.
