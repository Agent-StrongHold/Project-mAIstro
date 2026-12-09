---
inventory-delta:
  packages/maistro-core/tests: +4
---
# issue-2726-b8-round10-b5-recertification

Issue #2726 (M7-B8), round 10. Develop `1e8e74cefdccf5459adc4d85d4a4c2ec5a9ca664`
(B5, #2717 via PR #2732) landed the durable
`maistro.workspaces.referral_attribution` authority that rounds 1-9 recorded as
unmerged, so the certification branch merged it (`d740656880`) and this change
upgrades the two B8 clauses that were previously structural-only or
attribution-blind into executable production tests. No test was removed or
renamed; the 4 pre-existing `xfail(strict=True)` markers keep their rationales
(their owner surfaces — #2725/#2723 settlement, the Proposed D2 ADR — are still
absent from develop).

## What moved

`packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py`
(+4 node IDs: two tests × the two-store fixture):

- `test_ac3_self_referral_is_refused_and_unrecorded_by_the_attribution_authority`
  — AC3 self-referral is now certified as executable production behaviour:
  `ReferralAttributionService.record_interaction` raises `SelfReferralError`
  and writes nothing (parametrized over the in-memory reference store and the
  durable SQLite twin, so the refusal is proven on both stores a deployment
  can select), and a replayed self-referral for a second customer is refused
  without disturbing a legitimate provenance recorded in between. The
  structural vocabulary test from round 8 stays as the regression guard on the
  evaluator/trial-flow side.
- `test_ac2_replayed_and_concurrent_referral_interactions_yield_one_attribution`
  — AC2's attribution half: a replayed interaction (same customer, the same
  instant rendered in another timezone, a latecomer referrer's token) returns
  the first-eligible record unchanged; eight concurrent invites under real
  interleaving (a yielding store wrapper — the same discipline as the
  provisioner fake) converge on exactly one attribution; the acquisition
  replay is idempotent, so one `ATTRIBUTED` row carries one attribution
  moment; a later different referrer cannot displace the winner
  (`first-eligible-wins`); and `ReferralAttribution` carries no monetary
  field, so a duplicated row could never double a reward amount.
  Assertion binds: a deliberately duplicate-multiplying store stand-in
  (checked outside the tree) yields 8 distinct `attribution_id`s where the
  production store yields 1.
- The AC5 runtime purity probe's commercial tuple now also names
  `maistro.workspaces.referral_attribution` (the newly merged commercial
  module), so the fresh-interpreter import-closure check covers it; the
  closure stays empty.
- `test_m7_certification_readiness.py` — the `xfail` reason was corrected in
  place (still 2 node IDs, no count change): B5 (#2717) is merged since
  develop `1e8e74cef`, so the gate now lists the remaining real gaps (B4
  #2716, B7 #2723 and its migration, D1/D3/D4) instead of a stale B5 entry.

## Evidence

- `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py -q`
  — **24 passed, 4 xfailed** (round 9 at this same suite: 20 passed, 4 xfailed;
  `pytest --collect-only -q`: 28 node IDs, +4).
- `uv run pytest packages/maistro-core/tests/fitness
  packages/maistro-core/tests/workspaces/referral_attribution
  packages/maistro-server/tests/api/test_adoption_b8_certification.py
  packages/maistro-server/tests/api/test_adoption_api.py -q`
  — 129 passed, 8 skipped, 5 xfailed. The 8 skips are B5's own
  PostgreSQL-requiring tests (`MAISTRO_TEST_PG_DSN` / `MAISTRO_TEST_DATABASE_URL`
  unset), identical to develop — this change adds no skip.
- `uv run ruff check .` and `uv run ruff format --check .` — clean.
- `uv run python scripts/check-suite-inventory.py` — matches with this note's
  `+4` on top of B5's own `2717-referral-attribution.md` note.
