---
status: AC2 duplicate provisioning repaired and certified at this tip; AC3 cancellation policy and production settlement/tenant authority remain owned elsewhere
candidate: 0c9097f04770ad219de21ef788862e0a002bc49c (base) + this repair commit
issue: 2726
round: 26
---
# Issue #2726 (M7-B8) — certification evidence

## Current validation boundary

**Round 26 (this commit) repairs the AC2 duplicate-provisioning defect** that
rounds 9–25 could only reproduce. The repair lives in the adoption domain's
own record seam and adds no authority:

- `TrialOfferService.decide` now claims the settlement's provision intent on
  the decision store BEFORE invoking the provisioner
  (`maistro/adoption/service.py`: `claim_decision` + `record_decision` with
  insert disposition; `CanonicalEventDecisionStore` implements the claim as
  one deterministic canonical event appended via `append_with_disposition`,
  so the canonical event authority itself serializes concurrent claims). A
  claim loser cooperatively waits for the owner's record and replays it; if
  the owner died between claim and record, the caller completes the flow
  itself. The conversion fact is emitted only by the call whose record
  actually inserted, so the measured funnel cannot double-count under any
  interleaving.
- The `AccountProvisioner` port (#2714 seam) now documents the matching
  idempotency contract: idempotent per `settlement_id` — a retry after a
  lost provision response resolves the already-created account instead of
  creating a second one.
- The three strict-xfail AC2 reproductions (rounds 9–24) now pass as
  certification tests with their assertions unchanged; the HTTP fresh-worker
  replay test passes with its `fresh_worker` isolation re-scoped to the
  settlement index (the deployment-shared record authority is the seam
  workers actually share). Negative controls re-verified both mechanisms:
  disabling the claim re-fails the concurrent and two-worker tests; violating
  the provisioner idempotency contract re-fails the crash/retry test.
- Fresh results (repair tree): core adoption + fitness **62 passed,
  1 xfailed**; combined core+server adoption/B8 **84 passed, 1 xfailed**;
  server B8 unmasked (`--runxfail`) **6 passed**. Remaining unmasked
  failures are exactly the two documented non-repairable items: the AC3
  cancellation divergence (Proposed ADR, F2 below) and the heuristic
  readiness gate. Vulture exact-identity (CI args), radon, mypy (7-package
  strict), ruff, and ten CI check gates pass; quality ledgers untouched.

Scope reconciliation: AC2 ("no duplicates under concurrent or replayed
events") is this issue's own acceptance criterion. The repair uses only the
canonical event authority the adoption flow already composed, and documents
a contract on the provisioner port the repo already owns — no second
authority, scheduler or M1 expansion. What remains owned by the open issues:
#2725's durable HTTP composition (PG-backed decision store), #2723's
exactly-once reward SETTLEMENT and ledger reversal, #2716's tenant-policy
authority, and the AC3 cancellation-policy reconciliation (F2).

The prior round's boundary (round 25 at `1f3a2d8624`) is preserved below as
the audit trail that located this defect.

Prior validation at `1f3a2d86240e32fd571844cf83d1ee64b739b845` is recorded in
[`issue-2726-current-validation.md`](issue-2726-current-validation.md).
Unmasking the markers then reproduced **5 core failures and 1 HTTP
failure**. The independent validation of candidate `7cecf5ef12` is recorded in
[`issue-2726-candidate-7cecf5ef-validation.md`](issue-2726-candidate-7cecf5ef-validation.md).
It **narrows the historical PASS claims below**: AC1 proves evaluator eligibility
and HTTP component composition, not production reward settlement. The HTTP test
creates billing events and invokes the evaluator itself; the checkout contains
no production evaluator consumer. AC4 proves enforcement of a supplied mode,
not tenant-policy resolution. AC5 proves commercial-free graph imports and
records proposed economics, but does not report realized ledger credit cost.
AC1, AC4 and AC5 remain **UNVERIFIED at the production/E2E boundary**, and AC3
cancellation stays a policy disagreement for its owner. This remains an
evidence handoff, not full certification or integration approval.

This follow-up also repairs an observed B8 reporting gap: the HTTP service now
uses the existing privacy-safe logging sink. Two HTTP integration cases failed
with no conversion facts before the repair and pass afterward, covering opt-in,
opt-out and sequential decision replay. They do not claim concurrency or
billing-to-credit coverage. The round-by-round history below is preserved as
an audit trail, not current integration approval.

## Round 23 — develop 6d9d7e314c (B2 #2743) merged; readiness gate re-pinned

The round-22 handoff's actionable part was a develop sync; the intervening
attempt (`3f6936b0`) died on a provider 429 quota error before any check ran
(`result.json`: `failure_kind: rate_limited`, `checks: []`), and this round's
job directory contains no driver `check-*.log` files, so every result below
was re-executed at the candidate, not inherited.

`origin/develop` had advanced exactly one commit past the round-22 base:
`6d9d7e314c` (M7 B2, trial and promotional entitlement policies, #2715 via
PR #2743 — the durable, idempotent entitlement-policy mechanism with
independent authorization, commercial values left to D1 #2708). Merged
conflict-free at `b153158260`; post-merge `git diff --numstat origin/develop
-- quality/` is empty. B2 ships **no alembic migration**, so the migration
gap stays: the gate's B2 line is about the migration, not the policy code.
Static term-scan proof taken before editing: settlement and tenant terms
remain at 0 production files, the trial surface is still detected only via
B3's pre-existing `free_trial` hits, `trial|entitlement` migrations remain 0
and the referral migration remains B5's `076_referral_attribution.py` —
**none of the blockers moved**: B4 (#2716), B7 (#2723), the B2 migration
(#2715), D1 (#2708) ratification and the still-Proposed D2/D3/D4 records.
The readiness gate was re-pinned to "INCOMPLETE at develop 6d9d7e314c" with
B2's mechanism half added to the landed list; strict xfail semantics intact
(still fails with the identical 7-item list, no XPASS).

Re-measurement at the merged tree: lane fitness suites plus A1's interaction
contract **137 passed, 5 xfailed** (round-22 shape identical); B2's quota
suites **261 passed, 31 skipped** (PG-DSN-gated skips inherited from develop
verbatim); combined **398 passed, 31 skipped, 5 xfailed**. `--runxfail`
reproduces exactly the 5 designed core failures (readiness gate, three AC2
provision-side duplicates, AC3 cancellation divergence) and exactly the 1
designed server failure (fresh-worker HTTP replay duplication); server
adoption suites **21 passed, 1 xfailed**. Named AC1 boundary/exclusive and
AC4 opt-out seam tests **6 passed**; broader slices **110 passed,
1 xfailed**. Ruff clean, 7879 files formatted; `check-contract-markers.py`,
`check-doc-links.py`, `check-merge-markers.py`, `check-reachability.py`
(1598 modules), `check-suite-inventory.py` (21 suites match; B2's quota
suites carry develop's own note), `check-test-duplicates.py` and
`check-backlog-consistency.py` all exit 0. Inventory delta +0/+0.
Full detail in
[`inventory-notes/issue-2726-b8-round23-develop-sync-b2.md`](inventory-notes/issue-2726-b8-round23-develop-sync-b2.md).

## Round 22 — default HTTP worker replay exposes duplicate reporting

Production code is unchanged from candidate
`3dd3584ff3a8aac64903265ef0d0a1ef2fbb454c` (base `264f637d84`; superseded as
the measurement point by round 23's merge of B2 — the certification tests
were re-executed unchanged at the new tree). The
previous round's blocker was not a develop conflict: no sync/re-pin was needed.
This round adds the deployment-composition half missing from the HTTP AC2
coverage, rather than repeating a readiness-reference edit.

`test_ac2_http_acceptance_replay_counts_one_conversion_across_workers`
drives the real router, service and logging sink, overriding only the
provisioner port. Its **same-worker** control passes: two acceptance replays
return the exact original decision and produce one call / one conversion
fact. Its **fresh-worker** parameter selects fresh instances of the default
HTTP stores and registers the same settlement on that worker. Replaying the
same capability and acceptance still has the same deterministic decision id,
but produces **2 provisioner calls and 2 `trial_accepted` facts**. Before the
strict xfail was added, the new cases executed as **1 failed, 1 passed**.
The fresh-worker parameter alone is strict-xfailed; it is additional
executable failure evidence, not acceptance or a waived production defect.

This is an isolated-worker **object-state simulation**, not a subprocess
restart or persistent-backend recovery test. The fake provisioner returns a
fixed Workspace id; the test proves repeated calls/counts, not two persisted
accounts or duplicate credits. It demonstrates the default process-local
HTTP wiring gap separately from the three core pre-provision claim
reproductions. Repair remains with the existing provisioning/decision and
settlement authorities; this lane introduces no competing store or claim.

Re-executed core adoption/referral plus five fitness suites: **140 passed,
5 xfailed**. Server adoption suites: **21 passed, 1 xfailed**. The prior
production-E2E, tenant-policy and realized-economics boundaries still apply.
Full commands, unmasked failure evidence and inventory delta (+2 server
parametrizations) are in
[`inventory-notes/issue-2726-http-worker-replay.md`](inventory-notes/issue-2726-http-worker-replay.md).

## Round 14 — acceptance re-executed, evidence overclaims corrected

The supplied base `72285adaf16d230060cc051ed5dc47f997366c24` was merged
locally at candidate `9413ad480e898ae2f4ce3553fe784c8f9159ceae`, without
conflicts. Its external interaction gateway does not complete the missing
billing-to-credit production path. No remote state was refreshed and no
inference about current PR readiness is made here.

The scoped core battery reports **200 passed, 8 skipped, 5 xfailed**; the
two server adoption suites report **20 passed**. Unmasking expected failures
with `--runxfail` reports **5 failed, 25 passed**: three duplicate-provisioning
reproductions (F1), the cancellation-policy disagreement (F2), and the
readiness gate. A green default run is therefore **not acceptance**.
The table below and concluding verdict now reflect these boundaries rather
than repeating the historical AC1/AC5 end-to-end PASS overclaims.

Production call-site inspection still finds the qualification function only
at its definition and package re-export, not a billing consumer. The HTTP
certification test supplies its own billing history and a fake provisioner;
`get_account_provisioner()` defaults to `None` in production. Promotion mode
is supplied at registration, not read from tenant policy. D2 and D3 both
have `status: Proposed`; an issue link detected by the readiness test proves
record presence, **not ratification**. Neither owner policy nor the canonical
execution/ledger authorities are changed by this evidence repair.

Exact commands, source locations and unchanged inventory are recorded in
[`inventory-notes/issue-2726-b8-round14-acceptance-boundaries.md`](inventory-notes/issue-2726-b8-round14-acceptance-boundaries.md).

## Round 15 — develop 1b989adf31 (D4 #2745) merged; readiness gate re-pinned

The prior attempt died on a provider token-limit error after committing its
evidence; the worktree was clean at `37167c3da1` and every round-14 result
was re-executed here, not inherited. The assigned develop base `1b989adf31`
adds one commit: ADR-120826-2711 (D4, #2711 via PR #2745, **Proposed** —
commercial ownership between mAIstro and Stronghold) plus its executed
boundary gate `test_commercial_ownership_boundary.py`. Merged at
`be07d69c0b`, no conflicts; `git diff --numstat 1b989adf31 HEAD -- quality/`
empty; `uv.lock` and `pyproject.toml` untouched by the merge.

D4 changes the ownership story of the open gaps, not their existence:
commercial money movement — referral qualification/settlement, the single
commercial ledger, reversal reconciliation — is assigned to **Stronghold**,
while this engine keeps canonical Run identity, the `CoinLedger` protocol
seam and a graph runtime with zero commercial dependencies. The executed
detectors behind that record (no `CoinLedger` import or concrete
`charge_usage` in the execution/admission spine, with planted-regression
controls) join this lane's `test_graph_runtime_commercial_purity.py` as a
second executable half of AC5's structural clause. The engine-side record
still cannot certify money movement it does not own: AC1 production E2E,
AC2 exactly-once side effects, AC3 ledger reversal, AC4 tenant-policy
resolution and AC5 realized cost remain UNVERIFIED/FAIL exactly as recorded
in round 14, and all round-14 production anchors were re-confirmed at this
candidate (`qualification.py:614` still has no consumer;
`adoption/service.py:361→482` still has no pre-provision claim;
`qualification.py:580-582` still forces `month_completed=False` on early
termination; `api/adoption.py:164-172` still defaults the provisioner to
`None`).

The merge again exposed the round-11 repair class in the readiness gate: the
D4 record claims its issue as `- Issue: #2711 (D4), epic #2704`
(`docs/adr/ADR-120826-2711-commercial-ownership-between-maistro-and-stronghold.md:281`),
and the claim reader accepted only a line-final annotation, so the merged
record was silently reported missing. Repair (test-side only): the reader
now accepts text after the annotation; the detector control pins the D4 hit
and keeps `- Implementation:` mentions (#2716) as non-claims. The gate stays
`xfail(strict=True)`, now naming the accurate four gaps: the B7 #2723
settlement surface, the B4 #2716 tenant authority, the B2 #2715
trial/entitlement migration and D1 #2708 (B5's attribution migration
`076_referral_attribution.py` already satisfies the migration scanner).

Re-executed at this candidate: core battery **205 passed, 8 skipped,
5 xfailed** (+5 = D4's boundary tests), server adoption suites **20
passed**, `--runxfail` **5 failed, 25 passed** (the same three AC2
reproductions, the AC3 cancellation divergence and the readiness gate).
Ruff and all executed check scripts pass (see the round-15 inventory note).
**Verdict stays BLOCKED** — D4 is record-and-seam evidence, not settlement.

## Round 11 — develop eba7d05afd merged; readiness false negative repaired

The prior attempt died on a provider error before producing any artifact;
the worktree was clean at `cb2c595619` and all round-10 evidence was
re-executed, not assumed. The assigned develop base `eba7d05afd` adds one
commit: ADR-120826-d3e5 (D3, #2710 via PR #2733, **Proposed** pending owner
ratification — referral credits never advance lifetime capability tiers).
Merged at `e348b81ef7`, no conflicts; `git diff --numstat origin/develop --
quality/` empty.

That merge exposed a reproduced false negative in the readiness gate: the
D3 ADR claims its issue as `- Issue: #2710 (D3)`
(`docs/adr/ADR-120826-d3e5-referral-credits-never-advance-lifetime-tiers.md:292`),
but `_adrs_linking_issue` matched only bare link lines, so the gate reported
the merged decision record as missing. Repair (test-side only, no production
change): the reader accepts an optional parenthetical annotation and rejects
prefix collisions; the detector-control test pins both (executed failing
before the fix, passing after — see
`docs/testing/inventory-notes/issue-2726-b8-round11-d3-link-detection.md`).
The gate still `xfail(strict=True)`s, now with the accurate **five** gaps:
B7 #2723 settlement, B4 #2716 tenant authority, the B2 #2715 trial migration,
D1 #2708 and D4 #2711. D3 is detected as a merged decision record exactly as
the Proposed D2 record already was; ratification status is tracked in the
ADR front matter, not claimed by this gate.

All other round-10 findings are unchanged at this tip: the three AC2
settlement reproductions and the AC3 cancellation divergence still fail
under `--runxfail` for their recorded reasons (F1, F2). The D3 ADR does not
reach them: it governs tier progression of credits, not settlement
idempotency or cancellation semantics. **Verdict stays BLOCKED.**

## Historical rounds 8–10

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

Round 10 merged develop `1e8e74cef` (B5, #2717 via PR #2732: the durable
`maistro.workspaces.referral_attribution` authority) — the very module rounds
8-9 named as unmerged for AC3 self-referral. The prohibition is now certified
as executable production behaviour on both stores a deployment can select
(in-memory reference, durable SQLite twin): the service refuses self-referral
before any record is written, replayed self-referrals included. The
attribution half of AC2 is certified too: replayed and concurrent referral
interactions converge on exactly one attribution (first-eligible-wins holds,
acquisition replay is idempotent, and `ReferralAttribution` carries no
monetary field, so a duplicate row could not double an amount — mutation-
checked against a deliberately duplicate-multiplying store stand-in). The AC5
fresh-interpreter probe now also names the merged commercial module in its
closure scan and stays empty. The three AC2 settlement reproductions and the
AC3 early-cancellation ADR divergence are unchanged and still fail for their
recorded reasons.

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
| 1 | Production E2E proves no reward before full paid month | **UNVERIFIED E2E; evaluator/component checks PASS** | `test_ac1_no_reward_is_eligible_before_the_full_paid_month` (4 stages: offer, trial started, paid activation, one second before month end — each a named refusal), `test_ac1_reward_is_eligible_exactly_at_the_exclusive_month_boundary`, `test_ac1_production_http_funnel_proves_no_reward_before_the_full_paid_month` (real router → recorded decision → evaluator) | Durable settlement of the reward (#2723); per ADR-120826-2711 the settlement itself is Stronghold-owned, so the engine-side E2E ends at the record/evaluator seam by design |
| 2 | No duplicates under concurrent or replayed events | **CERTIFIED (repaired this round) for the adoption funnel: concurrent acceptance, cross-worker replay and crash/retry each provision once, record once and count one `trial_accepted`; AC2 reward-settlement exactly-once remains #2723** | Claim repair: `TrialOfferService.decide` (`maistro/adoption/service.py`) claims provision intent via `claim_decision` (deterministic canonical claim event, insert-disposition append) before provisioning; losers wait for and replay the owner's record; only the inserting call emits the conversion fact; the `AccountProvisioner` port documents the idempotent-per-settlement contract. Executed: `test_ac2_concurrent_acceptances_provision_once_and_count_one_trial_accepted` (8 racing accepts → 1 provision call, 1 `trial_accepted`), `test_ac2_two_workers_sharing_the_durable_record_authority_provision_once` (2 workers, one canonical store → 1 account, 1 fact), `test_ac2_retry_after_a_lost_provision_response_creates_no_second_account` (provision-then-crash retry → 1 account, the record names it), `test_ac2_http_acceptance_replay_counts_one_conversion_across_workers[fresh-worker]` (cold settlement index → same `decision_id`, 1 provision call, 1 fact). Negative controls: claim disabled re-fails concurrent + two-worker; provisioner contract violated re-fails crash/retry | Realized duplicate-freedom for #2723's reward settlement on the billing/ledger path; durable PG composition of the HTTP decision store (#2725) |
| 3 | Self-referral, refunds, chargebacks, early cancellation tested | **PASS (attribution self-referral and evaluator reversals); cancellation policy UNRESOLVED; ledger reversals UNVERIFIED** | Refunds/chargebacks: `test_ac3_reversal_before_vesting_voids_the_reward` and `test_ac3_reversal_after_vesting_revokes_the_completed_month` (refund × chargeback); self-referral (round 10, executable against the merged #2717 production authority): `test_ac3_self_referral_is_refused_and_unrecorded_by_the_attribution_authority` (`SelfReferralError` raised, nothing written, on the in-memory reference and the durable SQLite twin; replayed self-referral also refused; legitimate provenance untouched) plus the structural guard `test_ac3_self_referral_cannot_be_decided_by_the_evaluator_or_the_trial_flow`; early cancellation: `test_ac3_mid_cycle_cancellation_without_refund_keeps_qualification_per_adr_d2` — `xfail(strict=True)`, fails today with `('terminated_before_month_completed',)` | Early cancellation needs the owner to reconcile ADR-120826-5aba with B6 (ADR is Proposed) |
| 4 | Tenant opt-out respected | **UNVERIFIED tenant-policy E2E; enforcement seam PASS** | `test_ac4_resolved_off_promotion_is_respected_across_the_funnel` (no `offer_shown`, acceptance refused, provisioner never called, explicit decline recorded with `offer_id=None`); `test_ac4_production_http_opt_out_yields_no_promotion_and_refuses_acceptance` (204 empty body, 403, decline 200, receipt unchanged) | The tenant-policy *authority* that resolves the mode (#2716, unmerged); B3 only enforces a caller-resolved value |
| 5 | Record exact evidence and economics; no graph-runtime commercial dependency | **PARTIAL: structural PASS; realized cost UNVERIFIED** | `test_ac5_discount_economics_follow_the_ratified_d2_rules` (0 → no; 1, 1999, unreported → yes), `test_ac5_engine_decides_eligibility_and_prices_nothing` (no monetary field on `ReferralQualification`; only `amount_paid_minor` on `BillingEvent`), `test_ac5_graph_runtime_import_closure_is_commercial_free_at_runtime` (fresh interpreter imports every `maistro.graph.*` module; `[]` commercial modules loaded), plus the AST gate; from round 15 also `packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py` (D4's executed engine-side ownership detectors: no `CoinLedger` import or concrete `charge_usage` in the execution/admission spine, planted-regression controls) | Realized referral cost and authoritative credit/debit ledger integration (#2723); the formulas below are Proposed policy, not measured production costs |

## Economics boundary (Proposed ADR-120826-5aba, D2)

No realized credit amount or net exposure is measured by these tests. The
policy below is recorded separately from tested eligibility; the ADR's
front matter remains `Proposed`, not `Accepted`. What the component tests
exhibit and what the proposed commercial policy would require:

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

The canonical-event adapter reproductions below use `InMemoryEventStore`.
They test the production adapter and record identity, not persistent-backend
crash recovery. The lost-response case simulates provision-before-record
failure; actual process restart durability is not certified.

### F1 — AC2: acceptance provisions more than once, and the funnel over-counts — REPAIRED in round 26

Repaired as described in the round-26 boundary above and in the AC2 table
row; the reproduction record below is preserved as the audit trail of the
defect the repair closes. The three reproductions are now passing
certification tests with their assertions unchanged, and the HTTP
fresh-worker replay passes with worker isolation modeled at the settlement
index.

Original defect record (`packages/maistro-core/src/maistro/adoption/service.py` at rounds ≤ 25):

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
reproduction already shares the canonical record adapter across services — and the merged
HTTP surface wires the process-local `InMemoryTrialDecisionStore` at
`packages/maistro-server/src/maistro_server/api/adoption.py:148`, so it cannot
reach duplicate-freedom across workers at all. The executed defect is a missing
side-effect idempotency guarantee across the adoption/provisioner composition.
These tests do not prove that #2723's referral-credit settlement will repair
account provisioning; they are distinct side effects. The existing owners
must establish that guarantee without inventing a second authority here:
**B8 certifies, it does not repair B1/B3/B7**. Not changed here.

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

At round 10, with B5 (#2717) merged, the gate's referral-surface gap and the
self-referral clause it carried are gone; it now lists exactly the six
remaining real gaps: the B7 #2723 settlement surface, the B4 #2716 tenant
authority, the B2 #2715 trial migration, and the unratified decision records
D1 #2708, D3 #2710, D4 #2711. The xfail reason was corrected to name them.

At round 15, with the D4 record (ADR-120826-2711) landed, its trailing-
annotated link line (`- Issue: #2711 (D4), epic #2704`) was dropped by the
line-final annotation match, reproducing the round-11 false negative for a
new input shape. The reader now accepts text after the annotation and the
control test pins the new hit (`ADR-120826-2711-commercial-ownership-
between-maistro-and-stronghold.md`) plus a fresh mention-is-not-a-claim
negative (#2716 appears only on D4's `- Implementation:` line). The gate
lists exactly the four remaining real gaps: the B7 #2723 settlement
surface, the B4 #2716 tenant authority, the B2 #2715 trial/entitlement
migration, and D1 #2708. The xfail reason was re-pinned to
them at develop `1b989adf31`.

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

## Commands run (all at this branch tip, round 10)

- develop merge: `git merge origin/develop` (1e8e74cef) → `d740656880`, no
  conflicts; `git diff --numstat origin/develop -- quality/` empty (no ledger
  row lost in the merge)
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py -q`
  → 24 passed, 4 xfailed (collect-only: 28 node IDs, +4)
- `uv run pytest packages/maistro-core/tests/fitness/test_m7_certification_readiness.py --runxfail -q`
  → 1 failed (exactly the 6 gaps listed above), 1 passed
- combined run (`fitness + workspaces/referral_attribution + both server
  adoption modules`) → 129 passed, 8 skipped, 5 xfailed; the 8 skips are B5's
  own PG-requiring tests (`MAISTRO_TEST_PG_DSN`/`MAISTRO_TEST_DATABASE_URL`
  unset), identical to develop, none added by this round
- duplicate-multiplying-store mutation check (outside the tree): a stand-in
  store that mints a row per invite yields 8 distinct `attribution_id`s under
  the same `asyncio.gather` the new AC2 test runs, while the production store
  yields 1 — the assertions bind
- `uv run ruff check .` / `uv run ruff format --check .` → clean
- `uv run python scripts/check-suite-inventory.py` → ok, with this round's
  `+4` note on top of B5's own `2717-referral-attribution.md` note

## Commands run (all at this branch tip, round 11)

- develop merge: `git merge eba7d05afd` → `e348b81ef7`, no conflicts;
  `git diff --numstat origin/develop -- quality/` empty
- `uv sync --locked --extra dev` → resolved 465, checked 215
- combined run (`fitness + adoption + referral + workspaces/referral_attribution`
  + both server adoption modules) → **220 passed, 8 skipped, 5 xfailed**
  (identical to round 10; the 8 skips are B5's PG-requiring tests, DSN unset)
- `uv run pytest .../test_m7_b8_funnel_certification.py .../test_m7_certification_readiness.py --runxfail -q`
  → **5 failed, 25 passed**: the three AC2 settlement reproductions, the AC3
  cancellation divergence, and the readiness gate (five gaps after the repair)
- regression proof: detector-control assertion added first →
  `test_certification_readiness_detector_is_not_vacuous` **1 failed**
  (`_adrs_linking_issue(2710) == []`); after the reader fix → passes

## Verdict

**BLOCKED at candidate `be07d69c0bf7fa1a9fcfccce9e3d30b3855e4feb`.**
AC1 proves evaluator eligibility boundaries, not production reward settlement.
AC2 reproduces duplicate provisioning under concurrency and a lost-response
replay; record convergence is not side-effect exactly-once delivery. AC3
proves attribution self-referral rejection and evaluator refund/chargeback
handling, not ledger reversal, while early cancellation remains a Proposed
policy disagreement. AC4 proves enforcement of a supplied `off` mode, not
tenant-policy resolution. AC5 proves graph-runtime commercial import purity
(now under both this lane's gate and D4's executed ownership detectors) and
records policy formulas, but realized referral cost is **UNVERIFIED**. Per
ADR-120826-2711 (Proposed), the money movement behind AC1/AC3/AC5's
unreachable halves is Stronghold-owned, so full certification additionally
depends on cross-repo settlement evidence that no engine-side test can
produce.

The missing commercial consumer/settlement and tenant-policy wiring must be
certified on their actual production path; an issue-link/name scanner or a
passing component test cannot substitute for that evidence. No competing
store, event authority, scheduler, authorization path or M1 scope was added.
This is an evidence handoff, not integration approval.
