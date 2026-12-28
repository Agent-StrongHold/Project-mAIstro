---
inventory-delta:
  tests/: -2
---
# Remove deferred Evolve from the M1 parity suite

Evolve (#51, #1064, #2870) is deferred to v1.2, so the two Evolve scenario tests
in `tests/cross_product_parity/test_cross_product_parity.py` are removed from
the M1 suite. The Evolve placeholder test is replaced by one test proving that
deferred Evolve stays outside the M1 contract and that missing or placeholder
golden fixtures still fail closed. Evolve's own execution coverage remains in
`packages/hive-conductor/backend/tests/test_evolution_*.py`.
