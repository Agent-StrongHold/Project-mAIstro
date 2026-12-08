---
inventory-delta:
  packages/hive-conductor/backend/tests: +29
---
# 2723 Referral credit settlement exactly-once ledger (+29)

Issue #2723 (M7/B7) adds an authoritative commercial referral ledger that
settles referral credits exactly once per (referrer, conversion_event_id)
pair, distinct from the provider quota panel (LiteLLM spend) and outside
the core graph runtime. The 26 test cases cover the five acceptance
criteria:

- **AC1 (exactly-once)**: single settlement, duplicate replay returns
  same record, 10 concurrent asyncio calls collapse to one reward,
  different events settle independently, same event with different
  referrers settles independently (5 cases).
- **AC2 (reversal)**: reversal debits balance while preserving the
  original settlement row (append-only), double-reversal is rejected,
  reversing a nonexistent settlement raises KeyError (4 cases).
- **AC3 (balance progression)**: empty balance, balance increments with
  multiple settlements, lifetime_credits never decreases on reversal
  (only net_balance reflects the debit), balances isolated per referrer
  (4 cases).
- **AC4 (provider quota separation)**: referral_ledger module has no
  import of provider_usage or litellm, settling a credit does not
  touch quota stores (2 cases).
- **AC5 (cross-repo conformance)**: maistro-core contains no referral
  settlement logic, the settlement service lives in hive-conductor
  (2 cases).
- **Route-level**: settle endpoint, idempotent replay via HTTP, reverse
  endpoint, reverse 404 for nonexistent, balance endpoint, empty
  balance, settlements list (7 cases — these are functional route tests
  that also exercise the service layer through the TestClient).
- **Attribution**: idempotent recording on conversion_event_id, and
  separate events create separate attributions (2 cases).

CI-repair round (2026-12-08, head 98680c8d56+): settlement and reversal are
authoritative commercial mutations, so ``PROTECTED_OPS`` now gates
``POST /v1/referrals/*`` on ``billing.write`` and the route tests drive
mutations as the admin/billing operator while the GETs stay authenticated-only
reads. Two new zero-permission refusal cases in ``test_scope_coverage.py``
prove the scope fires (+2 cases; route tests keep their node IDs). One further
exactly-once regression case proves the length-prefixed idempotency key keeps
``('alice:team', 'evt-1')`` and ``('alice', 'team:evt-1')`` distinct (+1 case).
Ledger stores are process-local; restart-durable ``JsonStore`` wiring is
recorded in ``services/referral_ledger.py`` as follow-up, not claimed.

Total: 26 test functions. A conftest fixture
(``_isolate_referral_ledger``) resets the process-local settlement
store between tests, matching the existing hive-conductor pattern
for domain-store isolation.
