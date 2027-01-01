---
inventory-delta:
  tests/: +1
---

# Hive direct-effect retirement (#2929)

`tests/test_check_direct_effects.py` adds one case. It pins the live ledger:
every Hive Conductor `MODEL_EFFECT` and `PM_POLLING_EFFECT` row is `RETIRE`
and cites ADR-122926-89d3. The Builders `responses_callable` row stays
`MIGRATE_TO_GOVERNED_INVOCATION`, because Builders left M1 and its direct
calls are a separate disposition.

No tests were removed and no skips were added.
