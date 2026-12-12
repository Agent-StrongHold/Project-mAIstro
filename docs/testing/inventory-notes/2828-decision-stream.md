---
inventory-delta:
  packages/maistro-core/tests: +12
---
# 2828 Needs-you decision stream: shared contract tests (+12)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Issue #2828 (M3-E, "Needs you: one decision stream across surfaces") required
executable evidence for its acceptance criteria, and the prior attempt shipped
`decision_stream.py` with **zero** tests — the "68 fleet_comms tests pass"
claims in its retros refer to the pre-existing suite, none of which touch the
new module. This change adds the contract tests the issue asks for, mapped to
the criteria they prove:

- `packages/maistro-core/tests/fleet_comms/test_decision_stream.py` (+9):
  two surfaces deciding one ask get exactly one outcome with an
  `already_decided` echo carrying the first decision (AC-1, including the
  global-stream variant for surfaces that only import the module); the
  rejection reason reaches the requesting lane's next turn as a corrective
  tool result carrying the reason verbatim, and the rejection reflects on
  the one shared inbox with the outcome and reason verbatim, so both the
  deciding surface and the requesting lane read the same correction (AC-2,
  "both reflect it"); a new revision of a
  subject ends an earlier approval, stamps the stale record with the
  superseding revision, and the lane is told the approval no longer applies
  (AC-3); every decision writes an audit event, invalidations are audited,
  duplicate decisions add no second record or event, and decisions land on
  the same bounded attention ledger the layer composes — one inbox, no
  second one (AC-4, extends #1049). Only the five `contract("behavioral")`
  markers are carried; the tests trace issue #2828 criteria, not SPEC-286
  ACs, so no `ac` ids are claimed.
- `packages/maistro-core/tests/fleet_comms/test_cli.py` (+3): the three new
  batch-driver ops (`decide`, `corrective_result`, `decision_audit`) — the
  production entry point that keeps the facade reachable from real code —
  are exercised end-to-end, including the repeat-decision echo and the
  audit-trail replay.
- `packages/maistro-core/tests/fleet_comms/test_public_surface.py` (+0 net:
  the facade-exposes-every-channel test gained three assertions, no new node
  IDs): pins `decide`, `corrective_result`, `decision_audit` on the
  composition root.

Other suite counts are unchanged.
