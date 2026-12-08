---
inventory-delta:
  packages/maistro-core/tests: +51
---
# Issue #2718 referral full-month qualification

The M7-B6 contract lands as a pure evaluator under
`packages/maistro-core/src/maistro/referral/`: authoritative billing events
fold deterministically into a one-full-month-of-paid-membership qualification
decision with its own audit evidence. No runtime wiring — the modules are
classified inactive contract leaves in `scripts/check-reachability.py` per the
#1893/#2625 precedent; the consumers are the attribution (#2717) and
settlement (#2723) lanes.

Test additions (51 collected node IDs, both files new):

- `packages/maistro-core/tests/referral/test_qualification.py` (46 tests) —
  the qualifying-month boundary (explicit billing period and the derived
  calendar month with month-end clamping, exclusive boundary instant),
  every negative the issue names (free trial only, initial payment alone,
  early termination, refund/chargeback of the qualifying payment), later
  reversals revoking a completed month while keeping its evidence, reversals
  of non-qualifying payments, unmatched reversals audited without flipping
  the verdict, discounts (partial qualifies, fully discounted does not,
  unreported amount trusts the settlement kind), input validation (naive
  datetimes, unknown event kinds, malformed settlements), decision determinism
  and the fold's own evidence-invariant refusal, and the package re-export
  shape.
  - Duplicate/out-of-order and as-of evidence (8 tests): a reversal of the
    qualifying payment delivered twice, a revocation delivered twice, an
    unmatched reversal delivered twice, the same id delivered both inside and
    beyond the evaluation horizon, three future deliveries of one id named
    once, all 120 permutations of a five-event set (replays included) yielding
    one identical record rather than merely one verdict, one `event_id`
    reported under two billing kinds rejected instead of folded away as a
    replay (a refund reusing a settlement's id must not pay out), and the
    evidence invariant still refusing an id counted twice, an id both folded
    and set aside, or a reversal both matched and unmatched.
  - Pending-at-activation boundary (4 tests): a late-posted settlement naming
    a period that already closed, and a period ending exactly at the settlement
    instant, must not qualify at paid activation and instead derive the window
    from the settlement instant; a stated period still running stays
    authoritative; a termination inside the bought period before the invoice
    posted interrupts the month.
  - Pinned scope (2 tests): a later uninterrupted paid month does not
    substitute for an interrupted first one (termination and refund cases), so
    widening eligibility stays an explicit D2 (#2709) decision.
- `packages/maistro-core/tests/referral/test_package_surface.py` (5 tests) —
  surface boundary: `__all__` resolves, exports are annotated, no export is
  an Enum (the referral lane declares no execution lifecycle), and the
  decision record is frozen audit evidence.

No test was removed or renamed. Every duplicate/out-of-order,
pending-at-activation and kind-collision test above fails against the revision
that first shipped this module (`0d6f1676`): the fold raised its own invariant
error on replayed reversals, ordered its evidence lists by delivery order,
silently dropped a refund that reused a settlement's id, and paid out on a
period that had already ended.
