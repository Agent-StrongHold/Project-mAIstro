---
status: partial — two acceptance criteria fail against the merged path; see findings
candidate: round-9 tip (this docs commit on 68623e3b96; develop
  82810ee544714f723aafcc5f7f49704e8867a49b merged at d80cd564b5)
issue: 2726
round: 9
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

Round 9 kept that verdict and deepened AC2. The criterion is "no duplicates
under concurrent **or replayed** events", and round 8 had only shown the
single-process concurrent case. Re-running everything at this branch tip
confirmed the two prior reproductions still fail, and added two more: the
durable path duplicates across workers even when they share the canonical
event store, and a replay after a lost provision response creates a second
account. That matters for the verdict because it removes the cheap fix from
the table: the defect is a missing pre-provision claim, not a missing lock,
so it cannot be closed inside B8 without inventing the very settlement
authority #2723 owns. The assigned develop base also moved from `e074944a` to
`82810ee5` (one frontend dev-dependency bump); nothing in it reaches these
suites, and it was merged at `d80cd564b5` so the certification is measured on
the base it will land on.

Executable evidence lives in:

- `packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py`
- `packages/maistro-server/tests/api/test_adoption_b8_certification.py`
- `packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py`
  (AC5 structural clause, unchanged, now running against a tree where the
  commercial packages exist)
- `packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`
  (what is still unmerged; corrected this round — see "Readiness gate repair")

## Acceptance criteria

| # | Criterion | Status at this branch tip | Executable evidence | Unreachable part |
|---|---|---|---|---|
| 1 | Production E2E proves no reward before full paid month | **PASS** | `test_ac1_no_reward_is_eligible_before_the_full_paid_month` (4 stages: offer, trial started, paid activation, one second before month end — each a named refusal), `test_ac1_reward_is_eligible_exactly_at_the_exclusive_month_boundary`, `test_ac1_production_http_funnel_proves_no_reward_before_the_full_paid_month` (real router → recorded decision → evaluator) | Durable settlement of the reward (#2723) |
| 2 | No duplicates under concurrent or replayed events | **FAIL** (3 reproductions) / PASS (in-process replay, replayed billing events) | Replayed: `test_ac2_replayed_and_reordered_deliveries_yield_one_identical_record` (5 deliveries, 3 timezone renderings, all 120 permutations → one record; `ignored_event_ids == ('evt-b8-trial-started', 'evt-b8-payment-settled')`) and `test_ac2_the_durable_record_authority_converges_and_leaves_the_loser_unnamed` (one canonical event per settlement). Concurrent: `test_ac2_concurrent_acceptances_provision_once_and_count_one_trial_accepted` (`assert 8 == 1`), `test_ac2_two_workers_sharing_the_durable_record_authority_provision_once` (2 accounts, 2 `trial_accepted` facts on one durable store), `test_ac2_retry_after_a_lost_provision_response_creates_no_second_account` (2 accounts after a provision-then-crash replay) — all `xfail(strict=True)`, all reproduced with `--runxfail` | Durable exactly-once settlement / pre-provision claim (#2723); the merged HTTP surface wires the process-local store |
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

## Findings (all reproduced with `--runxfail`)

### F1 — AC2: acceptance provisions more than once, and the funnel over-counts

`packages/maistro-core/src/maistro/adoption/service.py`

- `:11` — module docstring: "Provisioning runs at most once."
- `:361` `existing = await self._decisions.get_decision(...)`
- `:365` → `:482` `provisioned = await provisioner.provision_trial_account(...)`
- `:389` `recorded = await self._decisions.save_decision(decision)`
- `:393` emits `ConversionStage.TRIAL_ACCEPTED` for every caller

There is no claim between the read (`:361`) and the provision (`:482`). Three
executed reproductions:

| Reproduction | Executed result |
|---|---|
| 8 concurrent `decide(..., ACCEPTED)` on one settlement, one service (in-process) | 1 `decision_id`, 1 recorded workspace, **8 provisioner calls, 8 `trial_accepted` events** |
| 2 workers, each its own `TrialOfferService`, sharing ONE `CanonicalEventDecisionStore` over one canonical `EventStore` | 1 durable decision, **2 accounts (`ws-personal-a-1`, `ws-personal-b-1`) and `['offer_shown', 'trial_accepted', 'trial_accepted']`** — the loser's isolated personal Workspace is named by no record |
| Worker provisions, then dies before the append; participant retries (durable store) | `get_decision` is still `None`, so the retry runs the gate again: **2 accounts (`ws-personal-crashed-1`, `ws-personal-retry-1`)** |

Consequences that matter to B8 specifically: the conversion funnel the issue
exists to measure counts one acceptance as many, and every duplicate creates an
isolated personal Workspace (#2714) that no adoption record names — an account
no ledger row, receipt or decision refers to.

**Round 9 established the shape of the fix by ruling alternatives out.** The
durable record authority already works: `CanonicalEventDecisionStore` converges
concurrent appends of one settlement onto exactly one canonical event
(`test_ac2_the_durable_record_authority_converges_and_leaves_the_loser_unnamed`,
passing). A process-local lock cannot close the gap either — the second
reproduction already shares the durable store across services — and the merged
HTTP surface wires the process-local `InMemoryTrialDecisionStore` at
`packages/maistro-server/src/maistro_server/api/adoption.py:148`, so it cannot
reach duplicate-freedom across workers at all. What is missing is a claim taken
*before* the provision call (or a provisioner contract that is idempotent per
`settlement_id` in #2714). That is #2723's exactly-once settlement authority and
#2725's flow, not a B8 change: **B8 certifies, it does not repair B1/B3/B7**,
and inventing a claim store here would be the parallel authority the DoD
forbids. Not changed here.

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

## Commands run (all at this branch tip, round 9)

- `uv run pytest packages/maistro-core/tests/fitness -q` → 76 passed, 5 xfailed
  (before round 9: 75 passed, 3 xfailed)
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py --runxfail -q` → 4 failed (the four findings), 20 passed; re-run five times, identical results
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_certification_readiness.py --runxfail -q` → 1 failed (exactly the 8 gaps listed), 1 passed
- `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py packages/maistro-server/tests/api/test_adoption_api.py -q` → 18 passed
- `uv run pytest packages/maistro-core/tests/referral packages/maistro-core/tests/adoption -q` → 89 passed
- post-merge combined run (`fitness + adoption + referral + both server adoption modules`) → 183 passed, 5 xfailed
- `uv run ruff check .` / `uv run ruff format --check .` → clean
- `uv run python scripts/check-suite-inventory.py` → ok: 21 suites match with `+24` / `+2`
- `uv run python scripts/check-contract-markers.py` → exit 0
- `uv run python scripts/check-reachability.py` → exit 0
- `uv run python scripts/check-test-duplicates.py` → exit 0
- `uv run python scripts/check-merge-markers.py` → exit 0

## Verdict

B8 is **partially certified**: AC1 and AC5 pass end to end, AC4 passes at
the enforcement seam, AC3 passes for refunds and chargebacks, AC2 passes for
in-process replays and for replayed/reordered billing events. AC2 **fails**
under concurrency and under a provision-then-crash replay (F1, now with three
reproductions on both the in-process and the durable path), and AC3's
early-cancellation clause is unresolved between the `Proposed`
ADR-120826-5aba and the merged evaluator (F2). Three parts remain unreachable
until #2716, #2717 and #2723 merge. No parallel authority, store, scheduler or
M1 scope was introduced: the certification composes the merged modules and
names the two owner decisions (#2725/#2723 claim, ADR ratification) that must
land before this criterion can be signed off.
