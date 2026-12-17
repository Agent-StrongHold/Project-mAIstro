---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
---
# 3091-shared-rate-limit-key-derivation

Added `test_an_overlong_part_maps_to_the_same_stretched_key_on_every_pod` to
`packages/hive-conductor/backend/tests/test_auth_shared_rate_limit.py` (+1 test,
0 removed). It pins the derivation an overlong shared rate-limit key part is
replaced by: a fixed-salt PBKDF2-HMAC-SHA256 digest, so every pod derives the
same bucket key for the same caller.
