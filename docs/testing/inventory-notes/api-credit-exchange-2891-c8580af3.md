---
inventory-delta:
  packages/maistro-core/tests: +35
---

# api-credit-exchange-2891-c8580af3

Lane L2891, issue #2891 ([M3-F] API credit exchange: sats → provider credits
at the quota board's shadow price), implemented at exact starting head
`c8580af36f82d78cbc152863e49daeb70638d924` (develop base
`5fe850ae093d3792725f70eddd3b68a73a65ed61`). The manifest carried
`checks: []` and no `check-*.log` files exist in the job directory, so every
check below was executed first-party at the working head.

## What landed (35 new tests, no removals)

**Price feed — `packages/maistro-core/src/maistro/quota/shadow_price.py`
(new).** The quota board's burn ratio
(`(used/cap)/elapsed_fraction`, the arithmetic fleet-ops' `quota_pacing.pace()`
publishes) becomes a published sats price: `ShadowPriceQuote` carries the
ratio, the fee leg, `routing_multiplier`, `sats_per_1k_tokens`, and an
`estimated` flag for honest no-evidence pricing. A process-wide board
registry (the `get_default_usage_log` idiom) lets the routing layer consume
the real price instead of the provider config's static presented overage rate:
`router/scarcity.py` scales the paygo rate by the quote's multiplier;
`router/scorer.py` threads it; `router/selector.py` consults the default
board. Tests: `tests/quota/test_shadow_price.py` (18).

**Exchange seam — `packages/maistro-core/src/maistro/protocols/exchange.py`
(new).** `CreditExchange` protocol + `ExchangeBalanceRefused`, declared only —
every implementation is a commercial adapter (ADR-120826-2711 keeps money
state out of this repository; the fitness gate
`test_engine_ships_no_concrete_money_ledger` enforces it). The contract rules
live in the conformance suite, the same posture as the coin-ledger contract:
`tests/protocols/test_exchange_conformance.py` (13), with deliberately broken
adapters proving each rule non-vacuously (`quote-before-commit`,
`board-price-equals-the-ratio`, `call-debits-balance`,
`earnings-credit-balance`, `cap-only-shrinks`, `zero-balance-refuses`,
`settle-reconciles-within-rounding`).

**Admission refusal — `container.py`.** `Container.credit_exchange`
(protocol-typed, optional) is consulted by `_admit_chat_turn` through
`_require_exchange_balance` before any Run is minted: zero balance →
`ExchangeBalanceRefused`, no Run, no provider call. Unwired, the door admits
exactly as before. Fail closed for the anonymous fallback (armed even when
empty — it denies, ADR-072726-0d6b posture). Tests:
`tests/test_container_exchange_refusal.py` (4), driven through
`create_container` and the real run store.

## Scope reconciliation (issue text vs accepted ADR)

The issue's "conductor as counterparty" exchange implies balance state in the
engine; ADR-120826-2711 (accepted, blocking fitness gate) assigns money state
to the commercial product. The engine slice therefore ships the price feed
(quota evidence is explicitly engine-side), the seam, the admission-refusal
wiring, and the conformed contract; the ledger implementation is the
downstream adapter's, porting the named rules the way Stronghold's ledger
ports the coin contract. No competing ledger, scheduler, or authority was
introduced; the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` model
is untouched.

## Recorded quality-gate outcome (expected, campaign-normal)

- radon: 124 → 124 C-or-worse blocks, 0 new / 0 stale (the guard's branching
  lives in `_require_exchange_balance`, keeping `_admit_chat_turn` at its
  baselined complexity).
- vulture (CI argv, per-identity ledger): **3 new identities** — the protocol
  methods `exchange_credits`, `credit_earnings`, `settle_report`
  (`protocols/exchange.py`), which have no in-repo production caller by
  design (commercial side); **1 fixed identity** to prune —
  `sqlite_invocation_quota.py::unused method 'balance'`, now referenced by the
  container guard. Per lane prohibitions the ledger was not edited; these
  deltas need the standard grant-then-change round
  (`quality/vulture-baseline.json`), not a code change.
- ruff check / ruff format --check / mypy --strict (928 files): clean.
- contract markers: `scripts/check-contract-markers.py` OK.
- Targeted suites executed green: `tests/fitness/` (101 passed, 2 xfailed),
  `tests/quota/ + tests/router/ + tests/protocols/` (367 passed, 31 skipped),
  `tests/test_container_chat_runs.py + tests/test_container_exchange_refusal.py
  + tests/runs/ + agents/test_coin_ledger_conformance.py + agents/test_base.py
  + agents/test_outcome_names_its_session.py` (1856 passed, 428 skipped).
