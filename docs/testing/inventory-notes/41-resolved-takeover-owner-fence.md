---
inventory-delta:
  packages/maistro-core/tests: +1
---
# Resolved takeover owner fence

One PostgreSQL regression interleaves a successor token rotation after the
resolved takeover update and verifies the earlier caller cannot use that fence.
