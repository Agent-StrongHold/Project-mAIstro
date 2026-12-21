---
inventory-delta:
  tests/: +6
---
# Model-egress ratchet proof (#2930)

Six parameterized cases in `tests/test_check_model_egress.py` exercise the real
Git baseline resolver and authorization loader in an isolated temporary repository.
Each replaces a caller with a different identity while keeping the inventory count
constant and adding a candidate grant. Reachable, unreachable and Provider-boundary
report labels must all reject candidate-only authorization. Matching positive
controls accept a grant committed in the trusted base and reach the downstream
census gate. No production ledger or grant is changed.

The existing stale-row test now isolates staleness: the live caller is already
trusted and banked. Previously it also introduced an unauthorized live caller,
so it could pass even with stale-row enforcement removed. It now asserts the
specific stale-row diagnostic and absence of the unrelated failure modes.
