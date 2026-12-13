---
inventory-delta:
  packages/hive-conductor/backend/tests: +0
---

The Playwright voice-live plate suite adds one browser scenario, outside the
pytest inventory. It delays an admitted chat reply until after End and a new
consent, checks that the reply still reaches chat but not the new provider or
session ledger, and verifies that a fresh utterance still commits.
