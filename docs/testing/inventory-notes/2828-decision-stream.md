---
inventory-delta:
  packages/maistro-core/tests: +14
---
# 2828 Needs-you decision stream: shared contract tests (+14)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Issue #2828 (M3-E, "Needs you: one decision stream across surfaces") required
executable evidence for its acceptance criteria, and the prior attempt shipped
`decision_stream.py` with **zero** tests — the "68 fleet_comms tests pass"
claims in its retros refer to the pre-existing suite, none of which touch the
new module. This change adds registry/FleetComms contract tests mapped to
parts of the issue criteria. These are not complete product acceptance tests
(see the verification limits below):

- `packages/maistro-core/tests/fleet_comms/test_attention.py` (+1): the ledger's
  dedupe row speaks for its latest occurrence — a repeat inside the window that
  arrives with a detail replaces the row's detail (an empty-detail repeat erases
  nothing), so a row never carries news older than the ``last_at`` stamp beside
  it. This is the ledger-side contract behind the #2828 fix below: the owner
  digest renders ``entry.detail``, so a collapsed row showing the first
  sighting's detail hid later decisions from every surface reading the one
  inbox (Codex P2 against this lane: "rejecting v1 and then approving v2
  produces one attention entry with occurrences=2 and only the original
  rejection reason"). The dedupe identity is deliberately unchanged — still
  one row per (lane, kind, subject), preserving the pinned one-inbox collapse
  of an ask and its decision.
- `packages/maistro-core/tests/fleet_comms/test_decision_stream.py` (+10): two
  surfaces deciding one ask get exactly one outcome with an `already_decided`
  echo carrying the first decision (AC-1, including the
  global-stream variant for surfaces that only import the module); the
  rejection reason is returned verbatim by a direct call to
  `FleetComms.corrective_result`, and the rejection reflects on the composed
  fleet attention ledger with outcome and reason verbatim (partial AC-2;
  no model turn is executed); a decision at a new revision of a
  subject ends an earlier approval, stamps the stale record with the
  superseding revision, and the lane is told the approval no longer applies
  (AC-3); every decision writes an audit event, invalidations are audited,
  duplicate decisions add no second record or event, and decisions land on
  the same bounded attention ledger the layer composes (partial AC-4/AC-6;
  not the durable Workspace Attention projection from #1049). Markers: the new suite pins
  `contract("behavioral")` at module level and the touched suites keep
  their pre-existing module markers (`test_attention.py` behavioral;
  `test_cli.py` / `test_public_surface.py` boundary); the tests trace
  issue #2828 criteria, not SPEC-286 ACs, so no `ac` ids are claimed. The +10 includes this round's scenario
  test for the shared-inbox fix: a rejection at rev-41 followed by an
  approval at rev-42 on the same lane collapses into the one row whose
  detail shows the approval with its revision and reason verbatim — the
  stale rejection is gone — while the audit trail still carries both
  decisions (AC-4). `decision_stream.record_decision` now composes the
  decision event's detail with the revision (`decision approved at
  rev-42: ...`), and the existing ask+decision collapse test gained an
  assertion that the row shows the decision outcome, not just the ask it
  answered (AC-1 "both reflect it", same-lane case).
- `packages/maistro-core/tests/fleet_comms/test_cli.py` (+3): the three new
  batch-driver ops (`decide`, `corrective_result`, `decision_audit`) — the
  production module containing the command handlers — are exercised through
  private `cli._apply` calls, including the repeat-decision echo and the
  in-memory audit query. The actual CLI prints only the daily digest and
  discards these handler return values.
- `packages/maistro-core/tests/fleet_comms/test_public_surface.py` (+0 net:
  the facade-exposes-every-channel test gained three assertions, no new node
  IDs): pins `decide`, `corrective_result`, `decision_audit` on the
  composition root.

Other suite counts are unchanged.

## Verification limits (repair round at 8682e4f31b)

Independently executed: all 82 fleet_comms tests pass; the core suite inventory
matches 20854 collected identities. This round adds no tests; the +14 above is
unchanged. The exact-debt-ledger job's three checks and diff coverage pass
against develop base b51b303cfa without ledger amendments.

- AC-1: two callers of one registry share an outcome. Two independent
  `FleetComms` roots or real CLI invocations can record opposite outcomes for
  the identical ask; no shared durable product decision is proven.
- AC-2: a real CLI probe with/without `corrective_result` yields identical
  output (`run_envelope` discards `_apply` returns). No model receives a tool
  correction in these tests, and Workspace/HITL has no fleet_comms consumer.
- AC-3: exact-revision lookup rejects a different revision, but invalidation
  is triggered by another decision, not an actual artifact edit. Artifact
  lifecycle integration remains unverified.
- AC-4: audit events exist in a process-local list; a fresh root loses the
  trail. Durable audit/replay is not proven.
- AC-5: keyboard/screen-reader deciding against this stream is unverified.
  Existing Workspace accessibility tests are not evidence for this registry.
- AC-6: `backend/routes/attention.py` projects the existing #1049 inbox via
  `services.attention.list_attention`, not `FleetComms.attention`. No integration
  of the new stream with that inbox is proven. Do not count the separate fleet
  ledger tests as proof that Workspace Attention was extended.

The CI-repair evidence and acceptance counterexamples are recorded in
`REPAIR-2828-NOTES.md`. Passing static gates is not issue acceptance.
