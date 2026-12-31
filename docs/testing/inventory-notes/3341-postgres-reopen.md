---
inventory-delta:
  packages/maistro-core/tests: +1
---

# PostgreSQL reopen keeps ambiguous Invocation reconciliation (#3341)

`packages/maistro-core/tests/capabilities/test_invocation_reconciliation.py`
adds one case. A process death after the provider commits leaves an ambiguous
Invocation. A new PostgreSQL pool discovers it, settles it from provider
evidence, and a later pool reads the completed reconciliation.

The case skips when `MAISTRO_TEST_PG_DSN` is unset. No tests were removed.
