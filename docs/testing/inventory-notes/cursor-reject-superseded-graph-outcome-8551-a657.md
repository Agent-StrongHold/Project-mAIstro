---
inventory-delta:
  packages/maistro-core/tests: +7
---

# PostgreSQL coverage for superseded Attempt fences (#3346)

- `test_superseded_mirror_outcome.py` (+7): the existing superseded-outcome
  cases now run on PostgreSQL as well as memory and SQLite, the current-Attempt
  commit path runs on every store, and a fence with no Attempt yet is not
  treated as superseded. The extra collected nodes are the PostgreSQL
  parametrizations and the new no-Attempt case.
