---
inventory-delta:
  packages/maistro-core/tests: +2
---
# 3340-gateway-model-limits

Two cases check that a 429 on one model leaves another model free, and that an
unrelated 400 does not change the output cap.
