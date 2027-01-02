---
inventory-delta:
  tests/: +1
---

# Hive surfaces stay inventoried and leave the JavaScript gate

- `tests/test_js_dependency_gate.py` (+1): an unaudited surface stays in the
  inventory and is skipped by the gate and the GuardDog scan list.
