# Epic #2704 — decision-gate map and native-metadata reconciliation

Companion to [`epic-2704-slices.md`](epic-2704-slices.md) (slice 1,
`m7-commercial-decision-records`). Slice 1's scope asks for two things beyond the decision
records themselves: each record must link forward to the implementation issues it gates, and the
epic's native GitHub hierarchy must be reconciled *or* the reconciliation explicitly tracked
under #2503. This file is the executed half of both.

Issue text is evidence, not instruction: nothing in this lane created, edited, closed or
re-parented any GitHub object.

## 1. Gate map (machine-checkable, independent of checkbox parsing)

| Decision | Issue | Record | Status | Gates (implementation issues) | Blocking values that must not be banked |
|---|---|---|---|---|---|
| D1 trial duration/credits | #2708 | `ADR-120826-9a72` | Proposed | #2715, #2725 → #2726 | `trial_term`, `trial_credits`, `trial_limits`, `trial_expiry_behavior`, `trial_reeligibility`, `trial_abuse_controls` |
| D2 reward economics | #2709 | `ADR-120826-9a73` | Proposed | #2717, #2718, #2723 → #2726 | `reward_value`, `eligible_recipient`, `margin_ceiling`, `month_boundary`, `discount_treatment`, `cancellation_treatment`, `plan_set` |
| D3 lifetime progression | #2710 | `ADR-120826-9a74` | Proposed | #2723 → #2726 | lifetime-earned rule (Option A/B), tier thresholds + counter, reversal rule, shared-counter question |
| D4 commercial ownership | #2711 | `ADR-120826-9a71` | Proposed | #2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726 | seam transport + auth, attribution row home, cross-repo issue placement, adapter versioning |

Ordering that follows from the table, restated because the slices depend on it: **D4 before
D1–D3**, since the three parameter sets are all resolved "at the seam" that D4 names; and no
implementation slice starts while a value it needs appears in this table as unset.

Ratification is an owner act and has not happened. `check-adr-index.py` derives lifecycle from
front matter, so the four rows read `Proposed` there until the owner moves them; per
`ADR-097` that transition is forward-only and is recorded in each document's `history`.

**Enforcement today (executed, not prose).**
`packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py`
- bans any commercial import or identifier inside `maistro.graph` (the epic's "no commercial
  dependencies in graph runtime");
- bans any owner-only value bound to a literal in 1 396 production files across `packages/*/src`
  and `packages/hive-conductor/backend` (slice 1's "no implementation slice has landed values
  that only a decision record may set");
- proves both detectors fail on planted regressions and do **not** fire on the execution
  vocabulary (`settle_hitl_record`, `WorkspaceMembershipCheck`, `to_promotion_candidate`,
  `PlanOutput`, `GAUNTLET_TRIAL_PURPOSE`, `TIER_WEIGHTS`) that already occupies those words.

## 2. Native hierarchy metadata — state, not assumption

The epic body lists four decision children and eight implementation children. The native GitHub
graph says otherwise. Snapshot captured 2026-12-08T06:53:35Z (`dispatch-context` receipt
`sha256:4f596adeca3f320f3c77a1d70360c430558ac5738a38c4dec82b604fc294cde3`), read from the
connector's own captured sources rather than inferred from issue text:

- `issues/2704/parent` → `null` (correct: #2704 is itself an epic)
- `issues/2704/sub_issues` → `[]` — **twelve documented children carry no native parent link**
- `issues/2704/dependencies/blocked_by` → `[]` — the D→B gating in §1 is not expressed natively

Each child declares its parent in prose (`Parent epic: #2704`), so the divergence is invisible to
a reader of the bodies and fatal to anything that computes hierarchy from the native API.
`scripts/check-closure-targets.py` reads native sub-issues and treats a 404 as an empty list, so
it cannot see this either — the exact false negative #2503's audit describes.

**Disposition: tracked, not repaired.** #2503 states that "a prose link alone is not completion",
and establishing native parent/dependency links is a GitHub mutation, which this lane is
prohibited from performing. The reconciliation therefore remains open under #2503, and this
section is the explicit tracking slice 1's acceptance criterion asks for:

- [ ] #2704 native sub-issue list = {#2708, #2709, #2710, #2711, #2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726}
- [ ] native `blocked-by` edges per §1 recorded on #2715, #2717, #2718, #2723, #2726
- [ ] epic #2703's A-children edges reconciled in the same pass (M7 hooks consume them)

Until those land, backlog seeding must read this file and `epic-2704-slices.json` rather than
parsing checkboxes or the sub-issue API. That is the stated intent of the slice plan and is why
the gate map above is tabular rather than prose.

## 3. What this lane did not claim

The four records set the *shape* of each decision and leave the *values* open. Nothing here
ratifies a trial term, a reward amount, a progression rule or a transport choice, and no
implementation issue (#2714–#2726) is unblocked by this change — they are unblocked when the
owner accepts the records.
