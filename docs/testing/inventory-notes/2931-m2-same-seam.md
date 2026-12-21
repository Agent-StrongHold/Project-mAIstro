---
inventory-delta:
  packages/maistro-core/tests: +2
---
# #2931: M2 same-seam attachment

`capabilities/test_m2_same_seam.py` parametrizes explicit policy denial and a
policy dependency outage against the real SQLite production effect wiring.
Both cases assert refusal before Provider resolution, shared durable stores,
canonical identity/events, current denial of a completed effect, and no repeat
physical dispatch after closing/reopening the database. It does not certify
all shipped product paths or implement M2's security policies.
