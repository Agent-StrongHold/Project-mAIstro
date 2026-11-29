---
inventory-delta:
  tests/: +2
---
# Issue 376 frontend accessibility gate

Two focused checks cover the new source gate: a mutation-style fixture proves
font declarations below the 12px secondary-text floor are rejected, and the
checked-in frontend trees are executed through the real gate. Browser axe and
keyboard journeys remain in `packages/hive-conductor/tests/e2e/`, which CI runs
against the compose app.

Follow-up: these two cases now live in
`tests/test_check_frontend_accessibility.py`, so the root CI test job actually
collects them. The original `scripts/tests/...` inventory key was not a
registered suite and made the inventory gate fail; this note now names the
existing `tests/` suite rather than adding a new collection authority.
