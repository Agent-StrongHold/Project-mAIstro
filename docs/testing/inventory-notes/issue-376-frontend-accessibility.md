---
inventory-delta:
  scripts/tests/test_frontend_accessibility.py: +2
---
# Issue 376 frontend accessibility gate

Two focused checks cover the new source gate: a mutation-style fixture proves
font declarations below the 12px secondary-text floor are rejected, and the
checked-in frontend trees are executed through the real gate. Browser axe and
keyboard journeys remain in `packages/hive-conductor/tests/e2e/`, which CI runs
against the compose app.
