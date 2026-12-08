---
inventory-delta:
  packages/maistro-core/tests: +39
---

<!-- Suite identity per scripts/check-suite-inventory.py RECIPES: all 39 new
     tests collect under `packages/maistro-core/tests` (18 async acceptance
     and degenerate-path cases in test_referral_attribution.py + 7 sqlite
     durability/degenerate cases in test_sqlite_referral_attribution.py + 9
     wiring/backend-selection cases in test_referral_attribution_wiring.py +
     5 PostgreSQL catalogue-agreement cases in
     test_referral_pg_schema_agreement.py; the 3 wiring cases and the 5
     agreement cases gate on MAISTRO_TEST_PG_DSN / MAISTRO_TEST_DATABASE_URL;
     verified with `pytest --collect-only -q`).
     Package, suite files and branch are recorded here in prose rather than in
     the machine-read delta block, which the gate parses strictly as
     `<suite>: <±count>`. -->

# Issue #2717 — Durable privacy-safe referral attribution

## Summary

Added a focused `maistro.workspaces.referral_attribution` module that records
eligible referral provenance, enforces the acceptance rules, and persists on
both SQLite and PostgreSQL.

## New tests

`packages/maistro-core/tests/workspaces/referral_attribution/test_referral_attribution.py`
(18 cases), `packages/maistro-core/tests/workspaces/referral_attribution/test_sqlite_referral_attribution.py`
(7 cases), `packages/maistro-core/tests/workspaces/referral_attribution/test_referral_attribution_wiring.py`
(9 cases) and
`packages/maistro-core/tests/workspaces/referral_attribution/test_referral_pg_schema_agreement.py`
(5 cases) — 39 collected node IDs total.

1. `test_one_eligible_attribution_per_customer` — repeated acquisition returns the same attributed row.
2. `test_no_self_referral` — service raises `SelfReferralError` when referrer equals customer owner.
3. `test_tie_breaker_is_first_eligible_wins` — later provenance for the same customer is ignored.
4. `test_expired_provenance_cannot_be_attributed` — provenance past `expiry_days` is refused.
5. `test_concurrent_or_repeated_invite_cannot_multiply` — repeated/parallel invites stay idempotent.
6. `test_minimize_pii_and_honor_tenant_policy` — record carries no PII fields and is tenant-scoped.
7. `test_acquisition_without_provenance_is_refused` — `AttributionNotFound` when no provenance exists.
8. `test_policy_version_and_expiry_are_recorded` — policy version and computed expiry are persisted.
9. `test_no_reward_on_invitation_or_signup` — interaction alone creates only `PROVENANCE`, not `ATTRIBUTED`.
10. `test_unknown_tie_breaker_is_refused_at_policy_construction` — a policy whose tie-break the service cannot honour fails at declaration time.
11. `test_service_refuses_a_policy_whose_tie_break_it_does_not_implement` — the promotion path re-checks the tie-break, independent of the model validator.
12. `test_blank_identity_fields_are_refused` — the degenerate half of the non-blank identifier validator.
13. `test_a_supported_tie_breaker_passes_the_validator` — the explicit supported value survives the same validator.
14. `test_a_record_without_expiry_or_attribution_keeps_them_none` — "no expiry configured" stays distinguishable from an expired window.
15. `test_in_memory_set_attributed_without_provenance_is_refused` — store-level refusal, not a silent create.
16. `test_in_memory_set_attributed_is_idempotent_at_the_store` — the store-level twin of the idempotency contract.
17. `test_naive_acquisition_timestamp_is_read_as_utc` — a naive acquisition moment means UTC, not a `TypeError` on the expiry comparison.
18. `test_acquisition_predating_the_provenance_is_refused` — an out-of-order acquisition replay never attributes.
19–25. `test_sqlite_referral_attribution.py` — SQLite durability plus the durable twin's degenerate paths: provenance replay returns the existing row; promotion without provenance is refused; repeated promotion returns the winning row; and the two cross-connection races the instance lock cannot serialise — `test_a_second_connection_returns_the_first_writers_provenance` (the unique index decides, the loser returns the persisted winner rather than raising `IntegrityError`) and `test_a_second_connection_cannot_overwrite_the_first_attribution` (the conditional promotion keeps the first acquisition moment). Both inject the interleaving instead of racing a `gather`, and both were shown to fail against the pre-fix statements.
26–34. `test_referral_attribution_wiring.py` — Container exposure, the Container's derived `referral_attribution` seam reading the store it wired, SQLite backend selection, loud in-memory fallback, unmigrated-PG bootstrap via a recording pool (advisory lock + DDL), a bare database brought up and written through the wired store (PG-gated), and the PostgreSQL store-level refusal/idempotency pair (PG-gated).
35–39. `test_referral_pg_schema_agreement.py` (PG-gated) — migration 076 and `pg_store._PG_SCHEMA` compared against a real server's catalogue in two throwaway schemas: both sides create the table, columns/types/nullability/defaults agree, primary keys agree in column order, indexes agree, and the UNIQUE `(tenant_id, customer_id)` key that *is* "one eligible attribution per customer" survives on both sides. Shown to fail when the UNIQUE is dropped from `_PG_SCHEMA` alone.

## Validation run

```bash
uv run pytest packages/maistro-core/tests/workspaces/referral_attribution -x -q
uv run ruff check . && uv run ruff format --check .
RATCHET_BASE_REV=origin/develop uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'
RATCHET_BASE_REV=origin/develop uv run python scripts/check-reachability.py
RATCHET_BASE_REV=origin/develop uv run python scripts/check-reachability-provenance.py
uv run python scripts/check-reachability-dispositions.py
uv run python scripts/check-wiring-reads.py
uv run python scripts/check-ratchet-provenance.py
uv run python scripts/check-durable-table-inventory.py
DATABASE_URL=$MAISTRO_TEST_DATABASE_URL uv run alembic upgrade head
MAISTRO_TEST_DATABASE_URL=... MAISTRO_TEST_PG_DSN=... uv run pytest tests/migrations -q -x
uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests
```

Results recorded in the job report.
