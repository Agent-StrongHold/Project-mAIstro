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

These are **library-seam tests**, not production integration evidence. Money movement,
owner-wallet nesting, delegation, Phantom verification and bench lookup are supplied
by test fakes. No module in the repo imports `maistro.marketplace` from a process
entry point; by ADR-120826-2711 the concrete money/verification adapters live with
the one commercial ledger outside this repo (an earlier in-repo `EscrowLedger` was
removed as a second money ledger), and the runtime consumers are the epic #2889
slices the issue depends on (#2888 Lightning node, #2890 BIP-322 delegation, #2891
demand-side settle ledger). The three marketplace modules are therefore classified
as inactive contract leaves in `scripts/check-reachability.py` per the #1893/#2625/
#2718 precedent (closest siblings: the referral and entitlement leaves), and
`check-reachability-provenance.py` passes at the trusted 75-unreachable state
(75 unreachable of 1626 modules, base 09ad85d61ee5). Re-validated at head
37624f70b5: marketplace+fitness 137 passed / 2 xfailed (36 marketplace + 5
commercial-ownership alone: 41 passed), ruff check/format clean, and
`check-ratchet-provenance.py`, `check-shipped-surface-truth.py --require-clean`,
`check-suite-inventory.py` (+36 delta, 21 suites), `check-reachability.py`,
`check-reachability-dispositions.py`, the provenance variant (RATCHET_BASE_REV=
origin/develop) and `check-backlog-consistency.py` all exit 0. Consequently
AC1–AC4 remain
verified at the engine's identity/evidence authority only, not end-to-end; passing
these tests does not prove customers can use a deployed marketplace. The vulture
ratchet still reports 46 new identities — gate-verbatim categories at this head:
24 pydantic-declarative-field (`models.py` enum members and accepted/
attestation/reputation fields), 6 dataclass-declarative-field (`service.py`
settlement/verification locals `from_key`, `to_key`, `wallet_key`,
`expected_hash`), 14 core-public-api-surface (the service's public
bounty/escrow/reputation methods), 2 protocol-and-adapter-port
(`owner_balance_covers_maistro`, `net_sats`) — 1195 reviewed → 1241 findings —
that only a reviewed, develop-first grant can authorize (two-merge rule).
Re-checked this round: `origin/develop` is still `09ad85d61ee5` (grant not
landed); the full row list regenerates with CI's exact arguments
(`scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
'*/third_party/*'`). Production adapter composition and integration evidence are
still required;
any integration must preserve canonical Goal/Graph/Run/NodeRun/Attempt execution
and must not introduce a second money ledger or authorization authority.

## Additional library coverage

Plus the holes the first attempt left: the maistro cannot release its own escrow
(`test_maistro_cannot_release_its_own_escrow`), Phantom fails closed at release
(`test_phantom_failing_delivery_cannot_be_released`, `..._rechecked_at_release...`), first
valid wins and the escrow is state-guarded, the preimage is not derivable from the public
agreement id, per-job consolidation applies only the mild tier once
(`test_settle_to_user_applies_mild_consolidation_fee_once_per_job`), and
`test_marketplace_ships_no_money_ledger` keeps the module free of `charge_usage` and stored
balance state. Fakes for the money and verification seams live in the test module, not in `src`.
