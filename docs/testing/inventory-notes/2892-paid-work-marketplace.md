---
inventory-delta:
  packages/maistro-core/tests: +36
---

# #2892 paid-work marketplace

Adds `packages/maistro-core/tests/marketplace/test_marketplace.py` (36 nodes) for the
paid-work marketplace (#2892). develop carries no marketplace tests, so the suite grows by
the whole file; the escrow-ledger conformance copy the first attempt added under
`tests/agents/` is not carried forward (the engine ships no second money ledger,
ADR-120826-2711), so there is no compensating removal to record.

What the 36 cover, against the issue's four acceptance criteria and the owner's rule that a
customer buys labor, not authority:

- **AC1** list → accept under cap → escrow → attested release → *both balances reflect it*:
  `test_release_credits_maistro_and_owner_balances` asserts the maistro's and its user's
  balances as reported by the Lightning adapter (the user's is a superset of its maistros'),
  with inbound free (gross whole) recorded as settlement evidence.
- **AC2** cap refusal whatever the price: `..._insufficient_cap_fails`,
  `..._price_irrelevant_if_cap_missing`, `..._under_an_owner_who_did_not_delegate_is_refused`,
  and the structural guard `..._has_no_capability_injection_parameter` (the first attempt let
  the acceptor supply its own capabilities).
- **AC3** rejected delivery returns escrow and records a strike: `..._refunds_escrow_and_records_strike`,
  `test_dispute_delivery_refunds_and_records_strike`.
- **AC4** bench score from the Lightning key: `test_bench_score_resolvable_from_lightning_key`.

## Verification boundary (fresh writer check)

The 36 marketplace tests and five commercial-ownership fitness tests pass together
(`uv run pytest packages/maistro-core/tests/marketplace
packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -x -q`:
41 passed). Suite inventory also passes with the existing +36 delta; no tests were
added in this verification round.

These are **library-seam tests**, not production integration evidence. Money movement,
owner-wallet nesting, delegation, Phantom verification and bench lookup are supplied
by test fakes. A production-source search for `maistro.marketplace`,
`MarketplaceService` and `create_marketplace_service` finds only the marketplace
package itself. `check-reachability-provenance.py` reports all three marketplace
modules unreachable. Consequently AC1–AC4 remain unverified end-to-end; passing
these tests alone does not prove customers can use a deployed marketplace.
Production adapter composition and integration evidence are still required. Any
integration must preserve canonical Goal/Graph/Run/NodeRun/Attempt execution and
must not introduce a second money ledger or authorization authority.

## Additional library coverage

Plus the holes the first attempt left: the maistro cannot release its own escrow
(`test_maistro_cannot_release_its_own_escrow`), Phantom fails closed at release
(`test_phantom_failing_delivery_cannot_be_released`, `..._rechecked_at_release...`), first
valid wins and the escrow is state-guarded, the preimage is not derivable from the public
agreement id, per-job consolidation applies only the mild tier once
(`test_settle_to_user_applies_mild_consolidation_fee_once_per_job`), and
`test_marketplace_ships_no_money_ledger` keeps the module free of `charge_usage` and stored
balance state. Fakes for the money and verification seams live in the test module, not in `src`.
