---
inventory-delta:
  packages/maistro-core/tests: +35
  packages/maistro-server/tests: +16
---

# 2725-adoption-trial-offer

Issue #2725 (M7-B3): offer an optional free trial after a successful external
interaction. Adds the `maistro.adoption` domain flow (receipt + optional
opt-in + explicit consent + tenant promotion controls + privacy-safe
conversion events) and its `/v1/adoption` capability surface.

## New suites

- `packages/maistro-core/tests/adoption/test_trial_offer_service.py` — 35 tests:
  receipt derivation and byte-stability across accept/decline (AC1),
  unsettled-interaction negatives, explicit-consent gate (AC2), tenant
  promotion controls (AC2), originating-data leak scans (AC2), privacy-safe
  conversion-event vocabulary and pseudonym behavior (AC3), decision
  idempotency/conflict/integrity, canonical-event decision durability
  including concurrent duplicate convergence and stream isolation, and the
  end-to-end flows (AC4).
- `packages/maistro-server/tests/api/test_adoption_api.py` — 16 tests:
  fail-closed 503 on unconfigured key material, shared-secret settlement
  registration, receipt/offer/decision routes, 204-with-no-body when
  promotion is off, and the full end-to-end accept/decline mix (AC4).

No existing tests were removed or renamed; both deltas are pure additions of
new files.
