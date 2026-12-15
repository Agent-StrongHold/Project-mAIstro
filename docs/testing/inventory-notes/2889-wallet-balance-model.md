---
inventory-delta:
  packages/maistro-core/tests: +33
---

# #2889 slice 1 — wallet balance model (`wallet-balance-model`, P0)

Implements the first slice of the agent wallet economy epic (#2889):
per-principal balances on the `CoinLedger` protocol, allocations carved as
subsets of their parent, and atomic transfers — the money axis of the one
unified grant. The engine owns the contract and the conformance rules; the
durable ledger stays Stronghold's (ADR-120826-2711), so the reference adapter
lives under `tests/` where the conformance suite already lived.

+4 in `tests/agents/test_coin_ledger_conformance.py`: the three new named
wallet rules — `balance-nonnegative`, `transfer-atomic`,
`allocation-subset-of-parent` — joined `CONFORMANCE_RULES` (the suite's rule
tuple grows 3 → 6, and the reference adapter must now pass all six), and
four new deliberately-broken adapters prove the widened suite cannot pass
vacuously: one that overdrafts, one that tears a failing transfer
(debit-then-resolve, the classic partial write), one that grants cap refs
outside the parent's authority chain, and one that re-debits a replayed
grant. Each fails under `run_coin_ledger_conformance` with exactly the rule
it violates named in the message.

+29 in the new `tests/agents/test_wallet_balance.py`: the arithmetic and
concurrency half the rules only gesture at — balance math that conserves the
ledger total and bumps row versions, 50 concurrent paired transfers and
affordability-bounded concurrent overdraft/Allocation races asserted by exact
success counts (never wall-clock timing, so a check-then-await-then-write
adapter fails deterministically), allocation-chain integrity (the epic's
AC-1 shape: a maistro at 50% of the root, a subagent at 50% of the maistro,
caps deriving transitively and a grandparent-derived cap refused), transfer
idempotency under a repeated key with charges and transfers sharing one
ledger-wide namespace, unknown-principal `KeyError` fail-closed behavior,
and the scoped `PrincipalWallet` view that can only ever move the money of
the principal it attenuates. Two of the 29 pin the follow-up fix (commit
`c41c0564ea`): a transfer that would overflow the recipient's 64-bit row is
refused before either write, and a replayed allocation through the wallet
view returns the existing child even after the first attempt's debit — the
ledger resolves a replayed child id before it checks solvency, so a grant
whose response was lost in transit retries instead of failing pre-ledger.

The reference adapter and the wallet fixture constants moved to the sibling
`tests/agents/_coin_ledger.py` (the `planning_benchmark/_harness.py`
pattern) so the conformance suite and the balance tests drive one class and
cannot drift apart about what "conforming" means; that file carries no tests
of its own and adds nothing to this count.
