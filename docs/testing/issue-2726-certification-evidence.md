---
status: partial — two acceptance criteria fail against the merged path; see findings
candidate: 0f4aee8cf3 (merge of develop e074944abdf61d1b35f9e06e6a7af175a481f63f into 46ef4e1354)
issue: 2726
round: 8
---
# Issue #2726 (M7-B8) — certification evidence

Supersedes the BLOCKED record in
[`issue-2726-blocked-validation-157f1360d.md`](issue-2726-blocked-validation-157f1360d.md).
Rounds 1-7 could not certify because the commercial production path was
absent. It is not absent any more: develop `e074944a` ships the trial-offer
flow (B3, #2725 → PR #2735), the full-month qualification evaluator (B6,
#2718 → PR #2736) and the owner-ratified D2 economics (ADR-120826-5aba,
#2709 → PR #2731). This round merged that base and executed the
certification against it instead of re-recording a stale blocker.

Executable evidence lives in:

- `packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py`
- `packages/maistro-server/tests/api/test_adoption_b8_certification.py`
- `packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py`
  (AC5 structural clause, unchanged, now running against a tree where the
  commercial packages exist)
- `packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`
  (what is still unmerged; corrected this round — see "Readiness gate repair")

## Acceptance criteria

| # | Criterion | Status at `0f4aee8cf3` | Executable evidence | Unreachable part |
|---|---|---|---|---|
| 1 | Production E2E proves no reward before full paid month | **PASS** | `test_ac1_no_reward_is_eligible_before_the_full_paid_month` (4 stages: offer, trial started, paid activation, one second before month end — each a named refusal), `test_ac1_reward_is_eligible_exactly_at_the_exclusive_month_boundary`, `test_ac1_production_http_funnel_proves_no_reward_before_the_full_paid_month` (real router → recorded decision → evaluator) | Durable settlement of the reward (#2723) |
| 2 | No duplicates under concurrent or replayed events | **FAIL (concurrent) / PASS (replayed)** | Replayed: `test_ac2_replayed_and_reordered_deliveries_yield_one_identical_record` (5 deliveries, 3 timezone renderings, all 120 permutations → one record; `ignored_event_ids == ('evt-b8-trial-started', 'evt-b8-payment-settled')`). Concurrent: `test_ac2_concurrent_acceptances_provision_once_and_count_one_trial_accepted` — `xfail(strict=True)`, fails today with `assert 8 == 1` | Durable exactly-once settlement (#2723) |
| 3 | Self-referral, refunds, chargebacks, early cancellation tested | **PASS (refunds, chargebacks) / FAIL (early cancellation) / UNVERIFIED (self-referral)** | `test_ac3_reversal_before_vesting_voids_the_reward` and `test_ac3_reversal_after_vesting_revokes_the_completed_month` (refund × chargeback); `test_ac3_mid_cycle_cancellation_without_refund_keeps_qualification_per_adr_d2` — `xfail(strict=True)`, fails today with `('terminated_before_month_completed',)`; `test_ac3_self_referral_cannot_be_decided_by_the_evaluator_or_the_trial_flow` (structural: neither merged record carries an identity field) | Self-referral is the attribution lane's decision (#2717, unmerged) |
| 4 | Tenant opt-out respected | **PASS at the enforcement seam** | `test_ac4_resolved_off_promotion_is_respected_across_the_funnel` (no `offer_shown`, acceptance refused, provisioner never called, explicit decline recorded with `offer_id=None`); `test_ac4_production_http_opt_out_yields_no_promotion_and_refuses_acceptance` (204 empty body, 403, decline 200, receipt unchanged) | The tenant-policy *authority* that resolves the mode (#2716, unmerged); B3 only enforces a caller-resolved value |
| 5 | Record exact evidence and economics; no graph-runtime commercial dependency | **PASS** | `test_ac5_discount_economics_follow_the_ratified_d2_rules` (0 → no; 1, 1999, unreported → yes), `test_ac5_engine_decides_eligibility_and_prices_nothing` (no monetary field on `ReferralQualification`; only `amount_paid_minor` on `BillingEvent`), `test_ac5_graph_runtime_import_closure_is_commercial_free_at_runtime` (fresh interpreter imports every `maistro.graph.*` module; `[]` commercial modules loaded), plus the AST gate | — |

## Exact economics recorded (ADR-120826-5aba, D2)

What the engine exhibits, read from the merged path and pinned by the tests
above:

- **Reward unit**: one full paid month of the *referrer's* plan, priced from
  the amount actually settled for the vesting period. **No engine code
  computes an amount** — `ReferralQualification` is eligibility only (fields:
  `evaluated_at, qualifies_now, month_completed, paid_activation_at,
  month_ends_at, revoked_at, reasons, qualifying_event_id,
  reversal_event_ids, ignored_event_ids, excluded_future_event_ids,
  unmatched_reversal_ids`). Stronghold's billing path prices the credit.
- **Qualification is duration and settlement, not price.** The referred
  customer's settled amount after discounts is the only money the engine
  reads (`BillingEvent.amount_paid_minor`). A fully discounted settlement
  (`amount_paid_minor == 0`) bought no paid month → `no_qualifying_payment`;
  any positive amount, or an unreported amount, qualifies at the exclusive
  month boundary.
- **Qualifying month**: `[period_start, period_end)` as the provider states
  it, else the UTC calendar month starting at the settlement instant
  (January 31 → February 28/29). Boundary exclusive: eligible iff
  `evaluated_at >= period_end`.
- **Refund / chargeback before vesting**: qualification voided
  (`qualifying_payment_reversed`, `month_completed=False`).
- **Refund / chargeback after vesting**: reward reversed (`month_completed`
  stays `True`, `revoked_at` set, `qualifies_now=False`,
  `reversed_after_completion`) — the evidence settlement needs to debit.
- **Exposure**: computed from actual settled revenue, never list price; the
  engine exposes no plan/tier/list-price field on either record.
- **Net exposure** = referrer's effective monthly price − referred customer's
  actually settled qualifying revenue; bounded only by one month of the
  referrer's plan (ADR "Exposure accounting"). Not computable in-engine by
  design; recorded here so #2723 implements it from settled charges.

## Findings (both reproduced with `--runxfail`)

### F1 — AC2: concurrent acceptance provisions N times and over-counts the funnel

`packages/maistro-core/src/maistro/adoption/service.py`

- `:11` — module docstring: "Provisioning runs at most once."
- `:361` `existing = await self._decisions.get_decision(...)`
- `:365` → `:482` `provisioned = await provisioner.provision_trial_account(...)`
- `:389` `recorded = await self._decisions.save_decision(decision)`
- `:393` emits `ConversionStage.TRIAL_ACCEPTED` for every caller

There is no claim between the read (`:361`) and the provision (`:482`).
Eight concurrent `decide(..., ACCEPTED)` calls on one settlement, with a
provisioner that yields as real I/O does: `decision_id` converges to one
value (the store is idempotent) **but** the provisioner is called 8 times
(8 isolated personal workspaces, 7 orphaned) and 8 `trial_accepted`
conversion events are emitted. The funnel B8 exists to measure over-counts
acceptance 8×, and the "at most once" claim does not hold under
interleaving. Owner: #2725 (B3). A process-local lock would only hide the
multi-process case; the durable fix is to claim the decision identity before
provisioning. Not changed here — B8 certifies, it does not repair B3.

### F2 — AC3: mid-cycle cancellation — ADR and evaluator disagree

- `docs/adr/ADR-120826-5aba-referral-reward-amount-and-unit-economics.md:171-173`:
  "A referred customer who cancels mid-month but whose payment was not
  refunded still counts: the month was paid and not reversed. The
  qualification stands."
- `packages/maistro-core/src/maistro/referral/qualification.py:580`
  `terminated_early = _terminated_within(...)` → `:652` appends
  `REASON_TERMINATED_EARLY`; `month_completed` is forced `False`.
- `packages/maistro-core/tests/referral/test_qualification.py:168`
  `test_early_termination_inside_the_window_never_qualifies` pins the
  refusal from the #2718 issue text.

The ADR is `status: Proposed` (owner-ratified policy, implementation
blocked on ratification), so this record does not pick a winner. Either the
ADR carves out `membership_terminated` (immediate access loss) from
"cancels mid-month" (cancel-at-period-end), or B6 widens to the ADR reading;
both are owner decisions. The `xfail(strict=True)` test asserts the ADR
reading and must be removed by the reconciliation.

## Readiness gate repair

`test_m7_certification_readiness.py` scanned decision records by subject
phrase and migrations by `referral`/`attribution`. After D2 merged that
produced three false "present" answers: D1 (`trial duration`) and D4
(`commercial ownership`) matched only D2's *Out of scope* lines; a referral
migration matched an unrelated comment in
`alembic/versions/068_legacy_principal_ownership.py` ("historical
attribution"). The gate now keys on `Issue: #NNNN` link lines (how
ADR-120826-5aba claims #2709) and on the noun `referral`. It lists exactly
the eight real gaps: B4 #2716, B5 #2717, B7 #2723 and its migration, the
B2 #2715 migration, D1 #2708, D3 #2710, D4 #2711.

## Commands run (all at `0f4aee8cf3` + this change)

- `uv run pytest packages/maistro-core/tests/fitness -q` → 75 passed, 3 xfailed
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py --runxfail -k "concurrent_acceptances or mid_cycle"` → 2 failed (the two findings above)
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_certification_readiness.py --runxfail` → 1 failed (8 gaps listed), 1 passed
- `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py packages/maistro-server/tests/api/test_adoption_api.py -q` → 18 passed
- `uv run pytest packages/maistro-core/tests/referral packages/maistro-core/tests/adoption -q` → 89 passed
- `uv run ruff check .` / `uv run ruff format --check .` → clean
- `uv run python scripts/check-suite-inventory.py` → ok: 21 suite(s) match
- `uv run python scripts/check-contract-markers.py` → OK
- `uv run python scripts/check-reachability.py` → exit 0

## Verdict

B8 is **partially certified**: AC1 and AC5 pass end to end, AC4 passes at
the enforcement seam, AC3 passes for refunds and chargebacks, AC2 passes for
replays. Two criteria fail against the merged path (F1, F2) and three parts
remain unreachable until #2716, #2717 and #2723 merge. No parallel
authority, store, scheduler or M1 scope was introduced.
