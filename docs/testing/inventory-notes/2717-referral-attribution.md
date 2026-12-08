---
inventory-delta:
  package: maistro-core
  suite: tests/workspaces/referral_attribution/test_referral_attribution.py
  delta: +1 new test module, 8 async acceptance cases for #2717
  head: auto-2717-2717-record-durable-privacy-safe-referral
---

# Issue #2717 — Durable privacy-safe referral attribution

## Summary

Added a focused `maistro.workspaces.referral_attribution` module that records
eligible referral provenance, enforces the acceptance rules, and persists on
both SQLite and PostgreSQL.

## New tests

`packages/maistro-core/tests/workspaces/referral_attribution/test_referral_attribution.py`

1. `test_one_eligible_attribution_per_customer` — repeated acquisition returns the same attributed row.
2. `test_no_self_referral` — service raises `SelfReferralError` when referrer equals customer owner.
3. `test_tie_breaker_is_first_eligible_wins` — later provenance for the same customer is ignored.
4. `test_expired_provenance_cannot_be_attributed` — provenance past `expiry_days` is refused.
5. `test_concurrent_or_repeated_invite_cannot_multiply` — repeated/parallel invites stay idempotent.
6. `test_minimize_pii_and_honor_tenant_policy` — record carries no PII fields and is tenant-scoped.
7. `test_acquisition_without_provenance_is_refused` — `AttributionNotFound` when no provenance exists.
8. `test_policy_version_and_expiry_are_recorded` — policy version and computed expiry are persisted.
9. `test_no_reward_on_invitation_or_signup` — interaction alone creates only `PROVENANCE`, not `ATTRIBUTED`.

## Validation run

```bash
uv run pytest packages/maistro-core/tests/workspaces/referral_attribution/test_referral_attribution.py -x -q
uv run ruff check packages/maistro-core/src/maistro/workspaces/referral_attribution packages/maistro-core/tests/workspaces/referral_attribution
python scripts/check-durable-table-inventory.py
python tests/migrations/test_single_migration_head.py
```

Results recorded in the job report.
