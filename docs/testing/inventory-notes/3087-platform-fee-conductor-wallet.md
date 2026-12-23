---
inventory-delta:
  packages/maistro-core/tests: +36
---
# 3087-platform-fee-conductor-wallet

Thirty-six node IDs added under `packages/maistro-core/tests/agents/` for epic #2889's last
slice (issue #3087): the transaction fee that lands in the system conductor wallet. Nothing was
removed or moved between suites; the existing `test_coin_ledger_conformance.py`,
`test_wallet_balance.py`, `test_conductor_fee_*.py` and the fitness boundary gate are unchanged
in count and still pass.

One new file, `test_platform_fee.py` (+36):

- The platform-fee conformance (9 node IDs): the reference adapter passes all seven named rules
  (`collector-may-double-as-endpoint`, `fee-atomic-with-operation`, `fees-accumulate-in-system-wallet`,
  `in-legs-stay-free-under-platform-policy`, `policy-prices-every-priced-leg`,
  `revenue-reconciles-with-fee-rows`, `withdrawal-requires-admin`), proves it is one ledger across
  both `CoinLedger` and `PlatformFeeLedger` seams, and seven deliberately broken adapters each fail
  exactly the rule(s) they were built to break (7 parametrized node IDs) — so the suite cannot pass
  vacuously.
- The engine-owned half (19 node IDs): `PlatformFeePolicy` configures the owner's three-tier
  schedule with bps/min/max/collector and clamps only the legs that price; `FeeQuote` and the
  unpayable-floor refusal; `wallet_transfer_leg` reads up/down/lateral off the allocation hierarchy
  and refuses to guess lateral; `SystemWallet` refuses any row that is not the canonical
  chain-root principal; `AdminAuthorization` shape.
- The slice's five acceptance checkboxes (5 node IDs), each driven through the seams: one policy
  prices every wallet operation; fees accumulate in `system-conductor`; the fee is atomic with the
  transfer under its own `charge_key` (one key namespace with `charge_usage`); an operator reads
  revenue and withdraws to cold storage only under a verified admin signature; 100 transfers at 1%
  land exactly 1_000 sats in the system wallet (and the same hundred down the chain land zero).
- The attenuated `PrincipalWallet` view names the leg (2 node IDs): a subagent consolidating up
  pays the up tier, a lateral send must name its leg, a floor the transfer cannot cover is refused
  with nothing recorded and banks no key, and an adapter with no policy moves the full amount.

The reference adapter the suite drives (`_coin_ledger.MemoryCoinLedger`) gained an optional
`fee_policy`: with one, `transfer` takes the cut inside the same atomic movement, seeds the
collector as a chain root and records one audit row per cut under the movement's key; without one
it behaves exactly as before, which is why the slice-1 suites did not move.

The `collector-may-double-as-endpoint` rule (added with no node-count change — rules are not
parametrized as node IDs) pins how overlapping roles settle: nothing in validation or policy
forbids the collector from also being a transfer's sender or receiver, so the adapter must
aggregate per-principal net deltas before writing (sender −amount, receiver +(amount − fee),
collector +fee, summed per principal) — three independent balance writes from stale snapshots
clobber an endpoint leg and break ledger conservation. Against the pre-rule adapter the new probe
fails exactly this rule and no other (verified against the committed adapter, loaded from git).
