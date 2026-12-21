---
inventory-delta:
  packages/maistro-core/tests: +47
---
# 3086-credit-exchange-loop

Added `packages/maistro-core/tests/quota/test_credit_exchange.py` (+47 tests,
0 removed) implementing issue #3086 (epic #2889 slice `credit-exchange-loop`:
sats → provider credits at the shadow price):

- **AC-1 shadow price from burn ratio** (12 tests): `ShadowPriceBoard`
  prices model tiers in sats per 1k tokens from canonical
  `compute_quota_pace` telemetry — underburned quota drops the price below
  the anchor (clamped at `SHADOW_PRESSURE_FLOOR`), overburned raises it
  (clamped at `SHADOW_PRESSURE_CAP`), and every no-burn-signal status
  (`UNKNOWN`, `EXHAUSTED`, `EXPIRED`, `NOT_STARTED`) yields no quote at all
  (`UNKNOWN != 0%` honesty); `UNLIMITED` prices at the surplus floor with
  `burn_ratio=None` (a missing measurement is never rewritten); anchors are
  operator-configured (no hardcoded model list) and validated positive
  finite.
- **AC-2 exchange debits sats / credits the quota budget** (13 tests):
  `CoinLedger.exchange_sats_for_credits` moves sats atomically to the
  conductor counterparty (microchips conserved), grows the per-(model, tier)
  credit budget, floors the quote exactly, replays the original receipt
  under a repeated ledger-wide key, moves unconditionally when unkeyed, and
  refuses whole (insufficient balance, unknown principal `KeyError`, bad
  quotes, zero-credit exchanges, malformed sats) leaving every axis
  untouched.
- **AC-3 agent buys expensive-tier credits** (5 tests): through the scoped
  `PrincipalWallet` view at the board's quote; the view exchanges only its
  own principal; a drained agent cannot buy.
- **AC-4 cap subset invariant** (2 tests): the exchange carries no authority
  parameter, `cap_ref`/`allocation_parent_id` are unchanged after, and the
  conductor counterparty holds money with `cap_ref=None` so exchange spread
  can never mint a grant.
- **AC-5 end-to-end loop** (1 test): earn 10k sats → board quote (burn ratio
  2.4 → 4.8 sats/1k) → exchange → `budgets_for_exchange` materializes the
  receipt as a canonical token `QuotaBudget` on `SqliteInvocationQuota` →
  model calls reserve + settle against it → sats balance, credit budget, and
  quota balance all reflect; an overspending call is refused with
  `InvocationQuotaDenied`.
- **Anti-vacuity conformance** (2 tests): the exchange rules run against the
  conforming reference adapter and a deliberately broken adapter
  (`MintsCreditsFromNothing`) whose conservation violation is asserted
  verbatim.

Supporting production changes (same commit): `maistro/quota/shadow_board.py`
(new, the shadow-price board), `maistro/protocols/coins.py` (protocol +
`PrincipalWallet` exchange methods), `maistro/types/wallet.py`
(`ProviderCreditBalance`, `require_exchange_shape`),
`maistro/quota/entitlements.py` (`budgets_for_exchange` settlement
materializer), reference adapter exchange implementation in
`tests/agents/_coin_ledger.py`. Existing coin-ledger conformance and wallet
tests pass unchanged (41 pre-existing tests in
`test_coin_ledger_conformance.py` / `test_wallet_balance.py`).
