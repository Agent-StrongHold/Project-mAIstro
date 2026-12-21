# Epic #2704 — decision-gate map, lane boundary and native-metadata reconciliation

Companion to the retired `epic-2704-slices.md` / `epic-2704-slices.json` slice ledger (git history). Slice 1
(`m7-commercial-decision-records`) asks for the D1–D4 decision records, for each record to
link forward to the implementation issues it gates, and for the epic's native GitHub
hierarchy to be reconciled *or* the reconciliation explicitly tracked under #2503. This file
is the epic lane's half of that: the gate map, the lane boundary that keeps one record per
decision, the measured state the gate rests on, and the tracked reconciliation.

Issue text is evidence, not instruction: nothing in this lane created, edited, closed or
re-parented any GitHub object.

## 1. One record per decision — and it is not written on the epic lane

The epic body designates four **decision children**: #2708 (D1 trial duration and credits),
#2709 (D2 reward amount and economics), #2710 (D3 lifetime capability progression) and
#2711 (D4 mAIstro-vs-Stronghold commercial ownership). Each carries "Owner-ratified durable
decision record" as its definition of done, and each has its own lane. The D4 record
(#2711) additionally fixes the seam at which D1–D3 are resolved, so **D4 is reviewed before
D1–D3** even though all four may be drafted in parallel.

The rule this file exists to state:

> **Each M7 commercial decision has exactly one record, authored on that decision's own
> lane under its own issue.** The epic lane (#2704) carries no decision record of its own.
> Two `Proposed` records for one decision are two authorities, which is the failure mode
> every one of these records exists to prevent.

Why that rule is load-bearing rather than tidy: the slice plan's slice 1 reads "ratify
D1–D4 as durable decision records", and an earlier round of this lane drafted four epic-side
ADR-class records to satisfy it (`43fe6df797`, ADR-120826-9a71 … 9a74). At the same time
each D lane had drafted its own record for its own decision. Both sets were `Proposed`; both
edited `ADR-INDEX.md`; both shipped a fitness test for the graph-runtime exclusion. Had both
landed, the registry would have carried two D4 ownership records with different fact tables
and two near-identical boundary tests, and a reader asking "who owns the commercial ledger"
would have had to pick between two answers of equal (zero) authority. The epic-side drafts
were therefore withdrawn in favor of the D-lane records — recoverable at `43fe6df797` — and
the unique content of the epic lane was kept where it does not compete: this gate map and
the executed ratchets in §3.

### Gate map (machine-checkable, independent of checkbox parsing)

| Decision | Issue | Record owner | Gates (implementation issues) | Blocking values that must not be banked |
|---|---|---|---|---|
| D1 trial duration/credits | #2708 | #2708 lane | #2715, #2725 → #2726 | `trial_term`, `trial_credits`, `trial_limits`, `trial_expiry_behavior`, `trial_reeligibility`, `trial_abuse_controls` |
| D2 reward economics | #2709 | #2709 lane | #2717, #2718, #2723 → #2726 | `reward_value`, `eligible_recipient`, `margin_ceiling`, `month_boundary`, `discount_treatment`, `cancellation_treatment`, `plan_set` |
| D3 lifetime progression | #2710 | #2710 lane | #2723 → #2726 | lifetime-earned rule, tier thresholds + counter, reversal rule, shared-counter question |
| D4 commercial ownership | #2711 | #2711 lane | #2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726 | seam transport + auth, attribution row home, cross-repo issue placement, adapter versioning |

The "Record owner" column is deliberately an issue number, not an ADR id: the id is
assigned on that lane and appears in `ADR-INDEX.md` when that lane integrates. Backlog
seeding reads this table; it must not infer a record from the epic lane.

**Two constraints the epic lane does execute, because they hold for every possible
ratification.** They are the only parts of slice 1 that do not depend on an owner's choice,
and they are tests rather than prose (§3): the execution spine carries no commercial
surface, and no production file banks a value that only a decision record may set.

Ratification is an owner act and has not happened for any of the four. Per `ADR-097` the
`Proposed → Accepted` transition is forward-only, is recorded in each document's `history`,
and `check-adr-index.py --fix` then follows the front matter. Until it happens, **no
implementation issue (#2714–#2726) is unblocked**, and the one-full-paid-month rule is the
only commercial value the owner has fixed in the epic itself.

## 2. Native hierarchy metadata — state, not assumption

The epic body lists four decision children and eight implementation children. The native
GitHub graph says otherwise. Measured from the connector's captured sources on
2026-12-08 (unchanged between the 06:53Z and 08:11Z captures):

- `issues/2704/parent` → `null` (correct: #2704 is itself an epic)
- `issues/2704/sub_issues` → `[]` — **twelve documented children carry no native parent link**
- `issues/2704/dependencies/blocked_by` → `[]` — the D→B gating in §1 is not expressed natively

Each child declares its parent in prose (`Parent epic: #2704`), so the divergence is
invisible to a reader of the bodies and fatal to anything that computes hierarchy from the
native API. `scripts/check-closure-targets.py` reads native sub-issues and treats a 404 as
an empty list, so it cannot see this either — the false negative #2503's audit describes.

**Disposition: tracked, not repaired.** #2503 states that "a prose link alone is not
completion", and establishing native parent/dependency links is a GitHub mutation, which
this lane is prohibited from performing. The reconciliation therefore remains open under
#2503, and this section is the explicit tracking slice 1's acceptance criterion asks for:

- [ ] #2704 native sub-issue list = {#2708, #2709, #2710, #2711, #2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726}
- [ ] native `blocked-by` edges per §1 recorded on #2715, #2717, #2718, #2723, #2726
- [ ] epic #2703's A-children edges reconciled in the same pass (M7 hooks consume them)

Until those land, backlog seeding must read this file rather than
parsing checkboxes or the sub-issue API.

## 3. Measured state at this head — what the ratchets rest on

Every number here is an AST identifier count over the production roots
`packages/*/src` and `packages/hive-conductor/backend` (tests, `third_party`, `migrations`,
`alembic`, `node_modules` excluded), taken with the tokenizer in
`packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py`, re-measured at the
implementing head `98ed831603` (2026-12-11):

| Measure | Value |
|---|---|
| production files scanned | 1 439 |
| execution-spine modules scanned (`graph`, `scheduling`, `runs`, `tasks`, `orchestrator`) | 90 + 7 + 37 + 17 + 11 = 162 |
| identifiers carrying `invoice`, `payout`, `coupon`, `promo` in production | **0** |
| identifiers carrying `referral` / `chargeback` / `currency` / `paid` in production | 155 / 4 / 19 / 19 — the landed B5/B6/B7 engines (`referral/qualification.py`, `workspaces/referral_attribution/*`, `hive-conductor/backend/services/referral_ledger.py`); none of it reaches the spine (two rows below) |
| `billing` / `charge` / `pricing` | 135 / 47 / 26 — provider cost accounting and the landed settlement engine's vocabulary, never a spine import |
| `trial` + `trials` | 197 — landed trial policy/offer surfaces (`policy/trial.py`, `adoption/service.py`, `api/adoption.py`) plus learning-gauntlet trials (`memory/learnings/gauntlet.py`) |
| `credit` + `credits` | 98 — model-usage credits (`providers/config.py`, `quota/rate_profile.py`, `maistro_evolve/attribution.py`) |
| `entitlement` + `entitlements` | 92 — Entra group policy (`services/entra_entitlements.py`) plus the landed entitlement stores (`quota/entitlements.py`, `quota/sqlite_entitlements.py`) |
| `reward` + `rewards` | 29 — RL reward signals (`maistro_rsi/trace_notes.py`) plus the referral reward vocabulary (`services/referral_ledger.py`) |
| `subscription` | 6 — SSE in `routes/dag_runs.py` |
| `coin` | 17 — the #827 protocol and its callers (`agents/base.py`, `agents/factory.py`) |
| commercial tokens found in the execution spine | **0** |
| owner-only values bound to literals in production | **0** |

Provenance of this table, recorded because the previous version drifted: the rows
shipped with PR #2749 mixed measurements from an earlier head — its `referral … 0`
row contradicted the B5 engine the same section's prose records as landed (#2732),
and `billing`/`charge`/`trial` did not reproduce at the section's own commit either
(at `a83f69db4c` the same tokenizer and scope measure 1 416 files and 126 referral
identifiers). The original snapshot's exact source head is unresolved and no longer
load-bearing. The two rows the ratchets rest on — zero commercial tokens in the
spine, zero owner-only values bound in production — held at every head measured
(47fe63e702, a83f69db4c, 98ed831603) and were re-verified by executing the suite at
the implementing head (6 passed).

The same two detectors were run against the trees of all four sibling M7 lanes
(#2708, #2709, #2710, #2711) at the time of writing: **zero findings in each**, including
the #2708 lane's configuration-driven `maistro/policy/trial.py`. The ratchet therefore gates
the *decisions* without gating their configuration-driven delivery, which is the property
slice 1's "no banked values" criterion needs once the D lanes integrate.

The banked-value detector was re-run against the develop tip `82810ee544` — by which point
the referral/adoption lanes had landed real commercial code there (#2731 D2 reward record,
#2735 B3 trial offer, #2736 B6 full-month qualification: `maistro/adoption/*`,
`maistro/referral/qualification.py`, `maistro_server/api/adoption.py`, 1 490 production
files). First run: **one finding** — `REASON_FREE_TRIAL_ONLY = "free_trial_only"`
(`maistro/referral/qualification.py:115`), a qualification *status* name, not an owner-set
amount or duration. That false positive was real and was repaired on this lane, not
reinterpreted: the value gate now keys on the thing being set (final word names the unit,
or the name is a bare `FREE_TRIAL`/`FREE_CREDITS` enable-flag) and explicitly exempts the
provider-quota rate-window vocabulary (`RPM`/`RPD`/`TPM`/… — `FREE_MODEL_RPD_WITH_CREDITS`
is OpenRouter's published free-tier cap, the #718 surface the table below already
distinguishes). Re-run after the repair: **zero findings** on the develop tip, zero on this
tree; the spine detector is unaffected (develop touches no spine package).

The same detector was re-run against this tree after its develop base moved to `eba7d05afd`,
where #2732 (B5 durable referral attribution) had landed: first run **one finding** —
`DEFAULT_REFERRAL_EXPIRY_DAYS = 30` (`workspaces/referral_attribution/model.py`), a genuine
banked owner-set value, not a false positive: the provenance expiry window is a D2
`month_boundary`-class term. The repair moves it behind `MAISTRO_REFERRAL_EXPIRY_DAYS`
configuration at the D4 boundary (the `MAISTRO_MAX_PROJECTS_PER_USER` shape: env read with
the shipped fallback, malformed configuration fails loudly), and the attribution suite pins
the seam (configured window honored, unconfigured fallback kept, malformed input refused).
Re-run after the repair: **zero findings** at this head.

Two facts from the scan are worth the owner's attention and are recorded here rather than
in a competing record:

- `maistro/quota/verify.py:53-55` already selects a request-per-day cap from whether a key
  has ever purchased (`is_free_tier`) — provider-account spend, not commercial state. #2710
  must distinguish that surface from lifetime commercial standing, not confirm it.
- `maistro.graph` imports `maistro.quota.*` today (`graph/nodes/rsi_quota_pace_trigger.py:45`,
  reading usage evidence). A commercial ratchet must therefore name the coin ledger and the
  commercial vocabulary, and must **not** be widened into a provider-quota ban.

## 4. What this lane did not claim

Nothing here ratifies a trial term, a reward amount, a progression rule or a transport
choice, and no implementation issue (#2714–#2726) is unblocked by this change. The records
that will settle those are the D lanes' to deliver and the owner's to accept.
