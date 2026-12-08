# Issue #2726 ([M7][B8] adoption funnel / paid-retention referral economics certification) — BLOCKED validation record

- Candidate SHA: `157f1360dd2ea5e87f355ffbc5860223e2914f6e` (= develop base for this lane)
- Date: 2026-12-08
- Verdict: **BLOCKED — certification target does not exist at this SHA**
- Lane: `auto-2726-2726-certify-adoption-funnel-and-paid-retention` (no code changes; this note is the only artifact)
- Precedent: the M3 certification lane recorded the identical verdict for the same
  structural reason (`docs/testing/issue-2724-blocked-validation-157f1360d.md`).

## Why blocked

Issue #2726 certifies the M7 adoption funnel and paid-retention referral economics:
invitation → resolution → trial → paid → full-month conversion, reward eligibility,
settlement through the authoritative commercial ledger. Its dependencies
(#2714 B1 progressive conversion, #2715 B2 trial entitlements, #2716 B4 tenant
branding/promotion policy, #2717 B5 referral attribution, #2718 B6 full-month
qualification, #2723 B7 exactly-once ledger settlement, #2725 B3 post-interaction
trial offer) are all **open** with **no linked PRs** (dispatch context captured
2026-12-08T05:04:50Z: `linked_pr_heads: {}`, 0 comments on #2726, 0 prior attempt
artifacts). The upstream owner decision gates the B-ladder is gated on (#2708 D1
trial duration/credits, #2709 D2 reward economics, #2710 D3 lifetime progression,
#2711 D4 cross-repo commercial ownership) are likewise open, so the *economics*
to certify (realized referral cost, reward eligibility) are not even defined yet.

Tree survey at `157f1360dd` confirms the B1–B7 production surface is absent:

- No referral surface anywhere: `grep -rl "referral"` over `packages/*/src` and
  `packages/hive-conductor/backend` → **0 files**; same for `ref_code`,
  `referral_code`, `referral_attribution`, `reward_eligib`, `qualifying_payment`,
  `full_month`, `settle_referral`, `trial_entitlement`, `paid_activation` → **0 files each**.
- No adoption-funnel or trial-entitlement schema: 81 migration files under
  `alembic/versions/` → 0 mention `referral`, `trial`, or `reward`.
- `maistro/extensions/attribution.py` is M9-I1 *extension provenance* attribution
  (extension identity → effect), not referral attribution — different concern,
  no payout semantics.
- Landed commercial substrate exists and is healthy (see below): the #827
  coin-ledger billing identity contract (`maistro/protocols/coins.py`,
  ADR-100826-c0e1), the #313 registration policy
  (`packages/hive-conductor/backend/services/registration_policy.py`), and the
  #491 OAuth identity linker (`maistro/auth/oauth.py`). These are the contracts
  B1/B5/B7 must build on; none of them implements referral economics.
- The epic decomposition artifact (`docs/planning/epic-2704-slices.{md,json}`,
  commit `99759f94fb`) lives on the unmerged `auto-2704-2704-decomposition`
  branch, not at this SHA.

Executing B8 without its dependencies would fabricate evidence against a
non-existent production path, or require implementing B1–B7 (plus D1–D4 owner
decisions) inside this lane — a scope violation against seven sibling lanes
running in parallel ("no parallel authority"; one issue per lane).

## AC-by-AC status

| AC (issue #2726) | Status | Evidence |
| --- | --- | --- |
| Production E2E proves no reward before full paid month | **UNVERIFIED — cannot execute** | No qualification, payout, or billing-event code exists (greps above); #2718/#2723 open |
| No duplicates under concurrent or replayed events | **UNVERIFIED — cannot execute** | No attribution/settlement idempotency surface exists; #2717/#2723 open |
| Self-referral, refunds, chargebacks and early cancellation tested | **UNVERIFIED — cannot execute** | No referral relationship or reversal reconciliation code exists; #2717/#2718 open |
| Tenant opt-out respected | **UNVERIFIED — cannot execute** | No tenant promotion/referral policy surface exists; #2716 open |
| Record exact evidence and economics; no graph-runtime commercial dependency | **UNVERIFIED** | Economics undefined (D1–D4 open); graph runtime confirmed free of commercial code today, but that is substrate health, not certification |

## Substrate health at candidate SHA (sanity, not certification)

- `uv run ruff check .` → **All checks passed** (pre-existing invalid-`# noqa`
  warnings in `packages/maistro-core/src/maistro/graph/nodes/discovery_scout.py`
  and `discovery_source_fetch.py` only).
- `uv run ruff format --check .` → **7766 files already formatted**.
- `uv run pytest packages/maistro-core/tests/agents/test_coin_ledger_conformance.py -q`
  → **8 passed** (#827/ADR-100826-c0e1: `charge_key` idempotency Run-scoped,
  `request_id` audit-only, canonical Run = billable unit).
- `uv run pytest packages/maistro-core/tests/auth/test_oauth.py -q` → **45 passed**
  (#491 identity linker).
- `uv run pytest packages/hive-conductor/backend/tests/test_registration_policy.py -q`
  → **57 passed** (#313 closed-default registration + single-use invitation tokens).

## Unblock path

1. Ratify D1–D4 owner decisions (#2708–#2711): trial duration/credits, reward
   amount/unit, lifetime progression, mAIstro vs Stronghold commercial ownership.
2. Land B1 → B2 → B3 → B4 → B5 → B6 → B7 (order per epic #2704) with their own
   AC-by-AC evidence; referral settlement rides the landed #827 coin-ledger
   identity contract and the downstream Stronghold ledger.
3. Re-dispatch B8 against the resulting SHA: production E2E over the merged funnel
   (invitation → resolution → trial → paid → full month → settlement), duplicate/
   replay, self-referral, refund/chargeback/early-cancellation negatives, tenant
   opt-out positives, with exact economics recorded from the ratified decisions.
