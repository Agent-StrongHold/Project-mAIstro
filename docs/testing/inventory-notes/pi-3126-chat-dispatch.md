---
inventory-delta:
  packages/hive-conductor/backend/tests: +3
---
# Chat tool dispatch

Three cases in `test_chat_voice_gates.py` cover a missing handler after
authorization, a local tool without provider credentials and an alias that
requires an authenticated caller. Existing gate tests remain in place.
