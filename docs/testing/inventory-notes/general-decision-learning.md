---
inventory-delta:
  packages/maistro-core/tests: +52
  packages/maistro-server/tests: +5
---
# general-decision-learning

Tests for general decision learning (ADR-122826-b70a):

- `tests/decisions/test_decision_engine.py` covers recording, responses, silence,
  full-history refit, isolation, reset and policy filtering.
- `tests/decisions/test_setup_cards.py` covers shared setup card selection.
- `tests/persistence/test_decision_learning_store.py` checks the memory, SQLite and
  PostgreSQL stores.
- `tests/decisions/test_nightly_refit_and_promotion.py` now covers full-history
  training in place of conflict pruning.
- `packages/maistro-server/tests/api/test_decisions_api.py` covers the HTTP routes,
  wiring and the refit loop.
