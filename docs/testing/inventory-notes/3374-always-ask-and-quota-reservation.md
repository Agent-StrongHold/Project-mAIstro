---
inventory-delta:
  packages/maistro-core/tests: +11
---
# 3374-always-ask-and-quota-reservation

Added eleven tests: each always-ask class requires a fresh approval bound to
the request payload, a split deletion still asks and cannot reuse the other
part's approval, and agent money spend is held and settled on the invocation
quota reservation ledger, including a concurrent ceiling check.
