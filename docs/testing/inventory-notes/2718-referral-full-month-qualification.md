---
inventory-delta:
  packages/maistro-core/tests: +37
---
# Issue #2718 referral full-month qualification

The M7-B6 contract lands as a pure evaluator under
`packages/maistro-core/src/maistro/referral/`: authoritative billing events
fold deterministically into a one-full-month-of-paid-membership qualification
decision with its own audit evidence. No runtime wiring — the modules are
classified inactive contract leaves in `scripts/check-reachability.py` per the
#1893/#2625 precedent; the consumers are the attribution (#2717) and
settlement (#2723) lanes.

Test additions (37 collected node IDs, both files new):

- `packages/maistro-core/tests/referral/test_qualification.py` (32 tests) —
  the qualifying-month boundary (explicit billing period and the derived
  calendar month with month-end clamping, exclusive boundary instant),
  every negative the issue names (free trial only, initial payment alone,
  early termination, refund/chargeback of the qualifying payment), later
  reversals revoking a completed month while keeping its evidence, reversals
  of non-qualifying payments, unmatched reversals audited without flipping
  the verdict, discounts (partial qualifies, fully discounted does not,
  unreported amount trusts the settlement kind), duplicate replay, out-of-order
  and as-of exclusion of future events, input validation (naive datetimes,
  unknown event kinds, malformed settlements), decision determinism and the
  fold's own evidence-invariant refusal, and the package re-export shape.
- `packages/maistro-core/tests/referral/test_package_surface.py` (5 tests) —
  surface boundary: `__all__` resolves, exports are annotated, no export is
  an Enum (the referral lane declares no execution lifecycle), and the
  decision record is frozen audit evidence.

No test was removed or renamed.
