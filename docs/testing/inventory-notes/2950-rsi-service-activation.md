---
inventory-delta:
  packages/hive-conductor/backend/tests: +7
---
# RSI service activation boundary (#2950)

`test_rsi_activation_contract.py` adds six service-entry refusal cases (cleanup
and greenfield, each with absent, malformed, and expired contracts). They assert
no run is registered and no coroutine scheduled. A seventh test starts work with
a valid contract, revokes it, and proves the next service call refuses without
adding work. The absent-contract case failed before the repair with
`Failed: DID NOT RAISE RsiPolicyError`.

This extends the real HTTP tests rather than replacing them: both entry paths
use the existing activation authority and contract loader. No scheduler or
independent authorization path is introduced.
