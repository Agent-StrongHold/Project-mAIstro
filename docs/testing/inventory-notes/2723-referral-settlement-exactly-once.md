---
inventory-delta:
  packages/hive-conductor/backend/tests: +54
---
# 2723 Referral credit settlement exactly-once ledger (+54)

Issue #2723 (M7/B7) lands the engine-side settlement adapter for referral
rewards: it consumes the B6 qualification contract
(`maistro.referral.qualification`, #2718), reuses the coin-ledger identity
discipline (ADR-100826-c0e1: server-generated `charge_key`, audit-only
`request_id`), resolves every amount through a configured reward-policy port
(ADR-120826-5aba: no engine code computes a dollar amount), and holds its
transactions in the hive-conductor `JsonStore` insert-once pattern so a
replayed billing event — concurrent, or after a restart — returns the
original receipt. It is distinct from the provider quota panel (AC4) and
outside core graph runtime (AC5). 52 cases in `test_referral_settlement.py`
plus 2 zero-permission refusal cases in `test_scope_coverage.py`:

- **AC1 (exactly once)**: single settlement; replayed provider events
  return the original; 10-way concurrency issues one reward; the
  insert-once store decision — not the asyncio lock — is proven
  load-bearing (an unconditional-write control mints >1 identity with the
  lock removed; the real store mints exactly one); restart replay with a
  warm cache and with a cold cache (second process) returns the original
  from the durable backend's conflict decision; a backend that cannot
  decide conflicts fails closed and writes nothing (6 cases).
- **Client-influenced ids (slice AC3)**: the same qualifying event for two
  different customers never suppresses a reward; `request_id` is audit
  correlation only; a second referrer for the same customer is refused;
  one customer earns once across distinct qualifying events; charge-key
  components containing `:` do not collide; self-referral is refused
  before any store is touched (6 cases).
- **Eligibility (B6 contract)**: initial payment alone (month incomplete)
  never qualifies; a qualification revoked by a post-completion chargeback
  is refused; reversed-before-completion, early termination, trial-only and
  fully-discounted conversions are refused (4 parametrized); the API has no
  field by which a caller asserts a verdict or tier (7 cases).
- **Reward policy**: unconfigured policy fails closed (503); a zero credit
  is a forfeiture, not a settlement; the amount comes from the policy, not
  code; a structural scan proves no money-named numeric literal is banked
  in the ledger or its models (4 cases).
- **Immutability**: the settlement record is frozen; evidence is returned
  as a copy, never the stored mapping (2 cases).
- **AC2 (reversal)**: debits the full credited amount; preserves the
  original settlement row; a replayed reversal event returns the original
  receipt; a different reversal event is refused (no second correction
  identity); unknown settlement raises (5 cases).
- **AC3 (balances)**: derived from the logs on every read; reversal changes
  net, not gross; isolated per referrer; no lifetime progression is asserted
  while D3 (#2710) is open (4 cases).
- **AC4 (quota separation)**: no provider-usage/httpx import; settlement
  leaves provider-usage state untouched (2 cases).
- **AC5 (cross-repo conformance)**: the adapter binds the same
  `evaluate_referral_qualification` fold as the core contract and carries
  the ADR-100826-c0e1 field names; a structural AST scan proves core graph
  runtime defines no settlement logic and imports nothing from the backend;
  the core qualification module defines no settle/reverse/ledger/reward
  symbol (3 cases).
- **Routes**: settle 200; replay via route (`is_duplicate`); unqualified
  409; self-referral 422; naive datetime 422; no policy 503; reverse and
  replay; second reversal event 409; unknown settlement 404; owner reads own
  balance/history; another principal's balance is 403; operator reads any;
  empty owner balance (13 cases).

Repair round (head b9e228f0eb + origin/develop): the independent review
found the idempotency key was entirely caller-supplied (one client event id
suppressed another customer's reward), the concurrency test passed with the
lock removed, restart replay minted a second reward, the "immutable" record
was mutable, a flat reward amount was banked against the ratified D2 record,
and the balance GETs were a cross-principal read. Each is closed by a case
above and reproduced against the previous head before the rewrite.
