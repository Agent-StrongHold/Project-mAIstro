---
inventory-delta:
  packages/maistro-core/tests: +0
---
# issue-2726-b8-round11-d3-link-detection

Issue #2726 (M7-B8), round 11. The assigned develop base moved to
`eba7d05afdc5572684f22e8c0644359661a337fa` (D3, #2710 via PR #2733:
ADR-120826-d3e5, Proposed pending owner ratification). The certification
branch merged it (`e348b81ef7`). No test node was added, removed or renamed;
the suite counts are unchanged (the delta block records `+0`).

## What moved

`packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`
(still 2 node IDs):

- `_adrs_linking_issue` matched only bare `- Issue: #NNNN` lines. The merged
  D3 ADR writes `- Issue: #2710 (D3)`
  (`docs/adr/ADR-120826-d3e5-referral-credits-never-advance-lifetime-tiers.md:292`),
  so the gate reported a merged decision record as missing — a reproduced
  false negative, not a guessed scanner finding. The reader now accepts an
  optional parenthetical annotation and still rejects prefix collisions
  (`#2710` is not `#27100`, `#271` matches nothing).
- `test_certification_readiness_detector_is_not_vacuous` gained two
  assertions pinning the annotated D3 claim and the prefix-collision
  negative. Executed **before** the reader fix: 1 failed
  (`_adrs_linking_issue(2710) == []`); after: passes.
- The `xfail(strict=True)` reason and unblock contract were corrected in
  place: the gate still fails, now with the accurate five gaps (B4 #2716,
  B7 #2723, the B2 #2715 migration, D1 #2708, D4 #2711). D3 is detected as
  merged, exactly as the Proposed D2 record already was — presence of the
  decision record, not a ratification claim.

## Evidence

- `uv run pytest packages/maistro-core/tests/fitness
  packages/maistro-core/tests/adoption packages/maistro-core/tests/referral
  packages/maistro-core/tests/workspaces/referral_attribution
  packages/maistro-server/tests/api/test_adoption_b8_certification.py
  packages/maistro-server/tests/api/test_adoption_api.py -q`
  — **220 passed, 8 skipped, 5 xfailed** (unchanged from round 10).
- `uv run pytest .../test_m7_b8_funnel_certification.py
  .../test_m7_certification_readiness.py --runxfail -q` — **5 failed,
  25 passed**: the three AC2 settlement reproductions, the AC3
  cancellation-policy divergence, and the readiness gate's five real gaps.