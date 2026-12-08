---
id: ADR-120826-2711
title: "Stronghold owns commercial money movement; the engine owns canonical identity, protocol seams and usage evidence"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-08
substrate:
  - maistro-engine#ADR-019
  - maistro-engine#ADR-100826-c0e1
  - maistro-engine#ADR-081226-9944
  - maistro-engine#ADR-085
implements: []
related:
  - maistro-engine#SPEC-100826-c0e1
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-084
  - maistro-engine#ADR-055
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-core/tests/agents/test_coin_ledger_conformance.py
  - packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-08
    reason: D4 decision record drafted against the owner direction in epic #2704 (2026-12-06) and the #2711 scope; ratification is the owner's, not the drafting lane's
---

# ADR-120826-2711: Stronghold owns commercial money movement; the engine owns canonical identity, protocol seams and usage evidence

Drafts the D4 decision record of epic [#2704](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2704) (#2711). The epic's owner direction (2026-12-06) requires: *"Explicit decision records resolve trial duration/credits, reward amount, lifetime progression, and mAIstro vs Stronghold service ownership before affected delivery"* and *"No commercial dependencies in graph runtime; deploy external interaction capability independently"*, with *"Decisions must be ratified before affected implementation, not guessed by the Fleet."* This record is submitted for owner ratification; per that direction, the affected M7 implementation children must not begin against it until it is Accepted. No verbatim owner ruling on the split itself exists yet — unlike ADR-120326-b51e, this record derives its decision from the corpus's settled dispositions rather than transcribing one, which is exactly why it is Proposed rather than self-declared Accepted.

## Context

M7 introduces money-adjacent behavior — trials, referral attribution, paid-month qualification, credit settlement — and nothing in the corpus names which side of the mAIstro/Stronghold split owns each piece. The record that does exist points one way but is scattered:

- **ADR-019** fixed the split rule: `maistro-core` is product-agnostic; multi-tenancy is Stronghold's.
- **ADR-100826-c0e1** (#827) fixed the coin-charge identity contract — billable unit is the canonical Run, `charge_key` is server-controlled and ledger-wide unique, `request_id` is audit correlation only — and named Stronghold's `PgCoinLedger` as the reference deployment, but explicitly did not say who owns *commercial* surfaces beyond engine spend.
- **ADR-085** governs spend control (budgets, quota veto, rate limiting) and explicitly pushed "multi-tenant quota partitioning" to Stronghold.
- **OUT-OF-SCOPE.md** records "Billing / invoicing / metering" under Stronghold scope, and **DECISION-BACKLOG.md** carries the same disposition — as one-line pointers with no integration contract, no source-of-truth statement, and no reconciliation/privacy/idempotency terms.
- **#718** built the canonical Invocation usage ledger: provider usage *evidence*, a separate surface from anything commercial.

Meanwhile the M7 children each assume an owner without a ratified record: #2715 ("reuse authoritative commercial services"), #2717 (durable privacy-safe attribution), #2718 (authoritative billing events), #2723 ("canonical ledger … Keep commercial logic out of core graph runtime", "provider quota ledger remains distinct", "cross-repo conformance"). Without this record, each child guesses its authority, and duplicate ledgers or graph-runtime business logic — the exact failure #2711 names — become the default outcome.

The gap this ADR fills is ownership and integration terms, not economics. Trial duration and credits (#2708, D1), reward amount and economics (#2709, D2), and lifetime capability progression (#2710, D3) are sibling decision records that stay open on their own tracks; nothing here fixes their values.

## Decision

**1. Stronghold owns commercial money movement.** Subscription lifecycle, trial entitlement grant/expiry/settlement, referral attribution of commercial provenance, reward qualification against billing events, credit/payout settlement, invoicing/metering, and reversal handling are Stronghold product surfaces. They own **one commercial ledger** — the single durable store of money state (charges, credits, payouts, reversals, balances). No second money ledger is minted anywhere: not in the engine, not per-feature, not per-repo.

**2. The engine owns canonical identity, protocol seams and usage evidence — never money.** mAIstro (`maistro-core` and the canonical execution spine) owns:

- **Canonical execution identity** — `Run → NodeRun → Attempt` (ADR-081226-a66b) and `Capability → Provider → Binding → Invocation`; every commercial or usage fact names these, because they are the only always-present, server-generated, retry-stable identities.
- **Typed protocol seams** — the `CoinLedger` protocol (`maistro.protocols.coins`) and any future commercial-event contract follow the same pattern: the engine declares the contract and conformance rules; the adapter (Stronghold) owns persistence, schema and migrations.
- **Provider-quota usage ledger** — #718's canonical Invocation usage recording is *evidence of provider consumption*, a distinct surface from the commercial ledger; it never settles money and the commercial ledger never re-derives it.
- **A graph runtime with zero commercial dependencies.** No commercial SDK import, no balance read, no entitlement check inside graph execution or admission. The engine's spend governance — ADR-054 sandbox budgets and ADR-085 quota veto — is cost containment, not commerce; it reads usage evidence, never commercial balances, and ADR-068's admission path checks authority without consulting commercial state.

**3. The event/API boundary is evidence out, money decisions in through contracts.** The engine emits canonical identity + usage evidence; commercial services consume that evidence through the protocol seams and decide everything monetary. Commercial state flows back only as: (a) adapter responses to protocol calls (receipts, per ADR-100826-c0e1), and (b) product-surface presentation. Graph runtime and admission never branch on commercial state; a trial offer is optional and never gates a transactional interaction (epic AC), and the external interaction capability (#2703) deploys independently of any commercial service.

**4. Source of truth and reconciliation.** The Stronghold commercial ledger is the sole source of truth for money. Reversals — refunds and chargebacks — are first-class commercial events that reconcile against the original qualifying evidence and can claw back pending or issued rewards; settlement that depended on reversed money is re-evaluated, not silently kept. Honesty semantics follow #718: missing or unreported evidence (e.g. a billing stream that omits an event class) is stated as missing, never treated as zero or as qualification. Drift between usage evidence and money settlement is surfaced to an operator/reconciliation owner; it is not auto-silenced in either direction.

**5. Privacy terms.** Referral attribution records commercial provenance separated from protected interaction payloads (#2717): stable attribution keys, minimal PII, tenant policy honored (#2716), and no inherited interaction data when a verified external identity converts to an account (epic AC — isolation, not inheritance). Reporting is privacy-safe by construction: aggregates and evidence references, not interaction transcripts. The PII-tier vocabulary of ADR-055 (Proposed; navigational) is the engine-side frame for what may cross the boundary.

**6. Idempotency terms.** Every money-moving operation carries a **server-generated** idempotency key naming its unit of work — the Run-scoped `charge_key` for engine spend (ADR-100826-c0e1), and server-generated attribution/qualification keys for referral settlement (#2723). A replayed or out-of-order billing event settles once; concurrent retries converge on one reward per qualifying new customer; **a client-supplied correlation id (`X-Request-ID` or any caller-chosen value) can never suppress, dedupe, or duplicate money movement.** Work arriving with no canonical key records unconditionally in the safe direction rather than dropping (same rationale as ADR-100826-c0e1).

**7. Cross-repository issue placement.** Engine repo (Project-mAIstro) hosts: substrate contracts (protocols, identity, evidence semantics), conformance suites proving adapters (as `test_coin_ledger_conformance.py` does today), and all graph/runtime concerns. Stronghold repo hosts: commercial service implementation — subscription, trial, attribution, qualification, settlement — including its schema/index migrations (per SPEC-100826-c0e1's downstream requirements). Epic #2704 remains the single coordination point; its implementation children (#2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726) and decision children (#2708, #2709, #2710) link back to this record.

### Ownership matrix — the placement answer, one row per affected issue

This is Decision 1–3 and 7 applied to each piece of M7 work, so no child has to infer its
authority. "Engine authority" names what already ships in this repo; nothing in the middle column
becomes a second money store.

| Affected issue | Who owns the commercial state | Engine authority it builds on | Where the work lands |
| --- | --- | --- | --- |
| #2703 external interaction foundation | nobody — no money state | canonical interaction/Run identity and the event spine | engine repo; deploys with no commercial dependency (epic AC) |
| #2708 D1 trial duration/credits | owner decision → Stronghold policy | none; the engine never stores a trial clock | decision record, then Stronghold configuration |
| #2709 D2 reward amount/economics | owner decision → Stronghold policy | none | decision record, then Stronghold policy |
| #2710 D3 lifetime capability progression | owner decision over Stronghold's ledger | usage evidence (#718) informs limits, never balances | decision record, then Stronghold policy |
| #2714 B1 progressive conversion | Stronghold presents and grants; consent state is product state | canonical identity + consent/conversion event evidence | engine: identity and evidence; Stronghold: the offer surface |
| #2715 B2 trial entitlements | Stronghold (grant, expiry, settlement) | canonical unit-of-work identity for server-generated idempotency keys; unchanged admission | Stronghold service, engine-side conformance only |
| #2716 B4 tenant branding / promotion policy | Stronghold (tenant configuration surface) | engine never branches on promotional or entitlement state | Stronghold; engine carries no branding authority |
| #2717 B5 referral attribution | Stronghold stores commercial provenance | engine emits the canonical interaction evidence; attribution keys are server-generated, never client-supplied | **conflict to settle at ratification** — the record says Stronghold store + engine evidence contract; develop already ships an engine-side durable store (`workspaces/referral_attribution`, PR #2732), see "M7 work already merged" below |
| #2718 B6 paid-month qualification | Stronghold's authoritative billing events, and Stronghold's qualification/settlement record | engine may host the deterministic evaluation contract over provider events, storing nothing (`referral/qualification.py`) | Stronghold authority + engine-side evaluator contract, see "M7 work already merged" below |
| #2723 B7 ledger settlement | Stronghold's **one** commercial ledger | `CoinLedger`-shaped contract + conformance suite; the provider-quota ledger stays distinct (#718) | Stronghold implementation, engine-side conformance suite |
| #2725 B3 post-resolution adoption | nobody — adoption is product behavior, not money | canonical Goal/Run evidence | engine repo, no commercial import |
| #2726 B8 funnel and certification | Stronghold owns the money facts of the funnel | engine supplies privacy-safe evidence references, not transcripts | both: Stronghold reporting source, engine instrumentation |

### Boundary evidence in the tree today

The split above is not aspirational prose; it describes what the engine already does, which is what
makes it a decision rather than a wish. Rechecked at draft time, and now executed by
`packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py`, which `quality.yml`
Pillar 7 runs as a blocking gate:

- **The execution and admission spine imports no commercial surface.** No module under
  `maistro/graph`, `maistro/scheduling`, `maistro/runs`, `maistro/tasks` or
  `maistro/orchestrator` imports `maistro.protocols.coins` or names `CoinLedger` /
  `charge_usage`; the fitness function fails on a planted import, so the line is checked rather
  than asked for. The only `billing`-adjacent hits in that spine are the provider-quota pacing
  node (`graph/nodes/rsi_quota_pace_trigger.py:45`, reading usage evidence) and the word
  "invoice" as a document-kind label (`graph/nodes/human_review_and_edit.py:38`). Reading quota
  *usage* is cost containment (ADR-085), which is exactly the line Decision 2 draws.
- **The engine's own commercial product surfaces stay out of the spine.**
  `maistro/workspaces/referral_attribution` (#2717), `maistro/referral` (#2718) and
  `maistro/adoption` (#2725) are legal engine modules — they just may not be reached from runtime:
  no module under `graph`, `scheduling`, `runs`, `tasks` or `orchestrator` imports them, and
  `test_execution_spine_does_not_reach_a_commercial_product_surface` fails if one starts to, while
  asserting all three packages still exist so a rename cannot void the guard.
- **No concrete money ledger ships here.** `CoinLedger` is a `Protocol`
  (`packages/maistro-core/src/maistro/protocols/coins.py:67`), injected rather than implemented
  (`packages/maistro-core/src/maistro/agents/factory.py:600`, `packages/maistro-core/src/maistro/agents/base.py:252`);
  no production module under `packages/*/src` or `packages/hive-conductor/backend` defines
  `charge_usage` — the fitness function asserts it, and the other `*Ledger` classes in the engine
  (`DecisionLedger`, `AttentionLedger`, `PromotionLedger`, `ExtensionQuotaLedger`, the quota usage
  log) carry no money state. So "one commercial ledger" contradicts nothing.
- **The idempotency rule is production behavior, not a proposal.** The only charge call site derives
  `charge_key = context.run_id or None` and passes `request_id` separately as audit correlation
  (`packages/maistro-core/src/maistro/agents/base.py:1256`), which is Decision 6's no-client-suppression
  rule already enforced, with adapter conformance proven by
  `packages/maistro-core/tests/agents/test_coin_ledger_conformance.py`.
- **The two ledgers are already separate modules.** Provider usage is recorded by
  `quota/recorder.py:75` (`CanonicalInvocationUsageRecorder`, #718) and bucketed by
  `quota/billing.py:1`, whose "billing cycle" is a time bucket for provider spend — not money state.
  Decision 4's "distinct surface" is a naming clarification over code that is already distinct.

### Contract kinds declared, and why `cross-service` is not one of them

ADR-032 makes a front-matter `contracts:` entry a claim `scripts/check-contract-markers.py` checks:
every declared kind must be marked on a runnable test in the record's `tests:` list. This record
declares `boundary` and `behavioral` because both are evidenced here —
`test_commercial_ownership_boundary.py` carries `@pytest.mark.contract("boundary")` on its five
cases (the execution spine reaches no coin seam and no commercial product surface, and no concrete
money ledger ships in this repo),
and the `tests:` list's other entry, `test_coin_ledger_conformance.py`, carries
`@pytest.mark.contract("behavioral")` over the charge-identity rules Decision 6 rests on.

`cross-service` is deliberately **not** declared, even though the decision's subject is a
service-to-service split. Per ADR-032, `cross-service` means a consumer-driven contract test —
A2A or published-MCP edge, provider CI running against consumer contracts. No such test exists in
this repository for the commercial seam: the engine's side is the protocol declaration plus
adapter conformance, and the provider half (Stronghold's billing/trial/attribution/settlement
counters) is exercised in the sibling repo's own suite. Claiming the kind here would be exactly the
unevidenced marker ADR-032 exists to refuse. When a cross-repo conformance suite for commercial
events lands — #2723 is the issue that would carry it — adding `cross-service` plus its marked test
is the correct move, and the gate will require it.

### M7 work already merged, read against this record

This record was drafted while sibling lanes were landing, so it is checked against what merged
rather than written against an empty tree. Three engine modules now exist that a careless reading of
the matrix above would call contradictions. Two are consistent with the record; the third is a real
placement conflict, and the record states it instead of hiding it. All three are answered by the
executed boundary, not by this paragraph:

- **`maistro/referral/qualification.py`** (issue #2718, landed as PR #2736 / develop `bc781574d7`)
  is a **pure evaluator** over provider-supplied `BillingEvent` records — its own docstring names it
  "an evaluator, not an authority", states it "owns no store, schedules no work, mints no identity",
  and cites #2711 as the still-open ownership decision. It contains no money vocabulary at all
  (`grep -cE "balance|credit|invoice|coin"` over the module returns 0), and it defines no
  `charge_usage` implementation, which `test_engine_ships_no_concrete_money_ledger` checks across
  every `packages/*/src` tree — the new package included. So Decision 1's "one commercial ledger"
  still holds: the durable qualification/settlement *record* and the billing authority stay
  Stronghold's; what is engine-side is the deterministic derivation contract over evidence, the same
  shape as the `CoinLedger` seam.
- **`maistro/adoption`** (issue #2725, landed as PR #2735 / develop `8ac3789522`) models the
  post-interaction receipt, the explicit trial decision and consent-gated provisioning. Its
  `TrialOffer` "intentionally carries no duration, credits or limits", deferring trial economics to
  #2709 and entitlements to #2715 — which is exactly the matrix row for #2725 ("adoption is product
  behavior, not money") and Decision 3's rule that a trial offer is optional and never gates the
  interaction.
- **`maistro/workspaces/referral_attribution/`** (issue #2717, landed as PR #2732 / develop
  `1e8e74cefd`) is different in kind, and this record does not quietly adopt it. It is a **durable
  store with its own migration** — `ReferralAttributionStore`, PG (`pg_store.py`), SQLite
  (`sqlite_store.py`) and `alembic/versions/076_referral_attribution.py` — wired into the canonical
  container as `referral_attribution_store` and the derived `referral_attribution` seam
  (`maistro/container.py:321`, `:339`). Decision 1 and Decision 7 place commercial provenance and its
  schema migrations in Stronghold, so **#2717's placement row is in open conflict with merged code**,
  and the record says that rather than ratifying it by silence. Two things narrow the conflict, both
  checked rather than asserted: it holds no money state
  (`grep -cE "balance|credit|invoice|coin|charge_usage"` over all seven modules returns 0; `model.py`
  stores opaque `customer_id`, `referrer_id`, `referral_token` plus policy metadata only, so Decision
  5's isolation half is honored), and it reaches no execution or admission path
  (`grep -rn referral` over `maistro/{graph,scheduling,runs,tasks,orchestrator}` → no hits; only
  `container.py` imports it), so Decision 2's commercial-free spine still holds — and
  `test_execution_spine_does_not_reach_a_commercial_product_surface` now fails if that changes. What
  it *does* settle unilaterally is open item 3 below: `model.py:12` publishes
  `DEFAULT_REFERRAL_EXPIRY_DAYS = 30` and a `first-eligible-wins` tie-break, values D4 explicitly
  declines to guess. Ratifying this record therefore has to answer, in order: does attribution
  provenance stay engine-resident as an evidence surface (in which case Decision 1's list is amended
  and Stronghold consumes it), or is the store relocated to Stronghold with the engine keeping only
  the emitted evidence plus the conformance contract? Until then the #2717 row is a recorded
  conflict, not an accepted placement — and the module cites no governing ownership record at all
  (`grep -rn "2711\|D4"` over its modules → no hits), which is the guessing #2711 exists to stop.

Where the first two do move this record, it is a clarification rather than a reversal: the #2718 row
says Stronghold owns the **authority and the record**, and the engine is allowed to host the
deterministic **evaluation contract** over billing evidence — because that contract is what makes
Stronghold's record reproducible, and the alternative (each side re-deriving the qualifying month) is
the duplicate authority this record exists to prevent. The privacy and idempotency terms (Decisions
5–6) are unchanged, and no merged module reads commercial state in an execution or admission path:
the spine scans in the fitness suite report nothing.

### Reconciliation of prior records

- **ADR-019 (Accepted)** — the split rule is confirmed and made concrete for commerce: product-agnostic core carries contracts only; every money-touching policy and store is Stronghold's.
- **ADR-100826-c0e1 (Accepted) / SPEC-100826-c0e1** — the coin contract is the template for seam 2/6 above; this ADR extends its no-client-suppression rule from coin charges to commercial settlement generally. It is not superseded; it is subsumed as the engine-spend instance of the same boundary.
- **#718's usage ledger** — confirmed distinct. "Provider quota ledger remains distinct" (#2723 AC) becomes an explicit ownership term in this record rather than an implementation wish.
- **OUT-OF-SCOPE.md / DECISION-BACKLOG.md** — the one-line "billing = Stronghold" pointers are anchored to this record, which adds the integration terms they lacked. The disposition itself is unchanged, so nothing leaves the Stronghold-scope bucket.
- **ADR-085 (Accepted)** — spend governance (budget/quota veto) stays engine-side and orthogonal; commercial entitlements never enter admission paths.

## Acceptance criteria

Per [#2711](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2711):

| Criterion | Where this record satisfies it |
| ---- | ---- |
| Ratify ownership/ADR, cross-repo issue placement and event/API boundaries | Decisions 1–3 carry the ownership and boundary terms, Decision 7 the repo placement, and the ownership matrix under Decision answers it per issue; ratification is the owner's acceptance of this record (procedure below) |
| Define source of truth, reconciliation, privacy and idempotency | Decisions 4–6, complete; the boundary-evidence section separates what is already true in this tree (protocol-only seam, Run-derived charge key, commercial-free graph runtime, distinct quota ledger) from what ships in Stronghold |
| Link all affected M7 implementation issues | Links below: epic #2704, decisions #2708/#2709/#2710, implementation #2703, #2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726, contracts #827/#718 — and every one of those issues carries a row in the ownership matrix |

Unresolved choices remain open by design (definition of done): trial duration/credits, reward economics, and lifetime progression are #2708/#2709/#2710's to resolve; no value in this record pre-commits them. Until this record is Accepted, nothing in it releases the affected children to implementation. The choices still open *inside* D4 itself, and the ratification procedure, are listed under "What this record leaves open" below.

## What this record leaves open, and how it gets ratified

Ratification is the owner's act. Accepting this record means flipping its front-matter `status` to
`Accepted` with an `accepted:` date, then re-running `python scripts/check-adr-index.py --fix` so the
index's derived columns follow, and moving `DECISION-BACKLOG.md`'s billing item from "decided in
draft" to decided. The `OUT-OF-SCOPE.md` pointer needs no change — the disposition was always
Stronghold's; this record is what it lacked, namely integration terms.

These choices are *inside* D4's scope and this record deliberately does not guess them, because each
is a product/operational ruling rather than an ownership rule:

1. **Transport of the commercial event/API boundary** — webhook, queue or polling projection from
   Stronghold's billing events into attribution and qualification (#2718, #2723). Ownership is
   decided; the mechanism is not.
2. **The "one full month" boundary definition** (#2718's own AC asks for it explicitly): calendar
   month vs billing period, and how discounts/part-month proration count. Decided by #2709's economics
   plus Stronghold's billing period, not silently in an implementation PR.
3. **Attribution tie-breaking and expiry policy** (#2717's own AC asks for it): the record fixes that
   the keys are server-generated and that attribution is Stronghold's, not which attribution wins a
   collision or how long it survives. Merged code has already answered this for itself —
   `workspaces/referral_attribution/model.py:12` publishes 30 days and `first-eligible-wins` — so
   ratifying D4 means adopting, overriding or relocating that, not deciding it from blank paper.
4. **Reconciliation cadence and the reconciliation owner** — Decision 4 says drift surfaces to an
   operator rather than being silenced; who that operator is, and how often, is unassigned.
5. **Retention of attribution keys and commercial evidence** against ADR-055's PII-tier vocabulary
   (ADR-055 is itself Proposed, so it is a frame here, not authority).
6. **Whether #2726's funnel/certification reporting reads the commercial ledger directly or through a
   projection** — ownership of the numbers is settled; the read path is not.
7. **Native GitHub hierarchy for #2711** — the live issue has no native parent, no sub-issue list and
   no `blocked_by` edges (checked 2026-12-08), while #2715–#2718 and #2723 each name #2711 as a
   dependency in their bodies. The prose links in this record are the authority until #2503
   reconciles the native metadata; this lane cannot mutate GitHub.

## Consequences

- Delivery children can now name their intended authority instead of guessing one — once the owner accepts this record: #2715/#2723 consume Stronghold's authoritative commercial services; #2717/#2718 record against Stronghold-owned stores fed by engine-emitted evidence; #2714/#2725/#2726 build on the identity/consent boundary without dragging money into it. Before acceptance, the epic's own ordering governs: no affected child starts.
- The engine gains a bright line that is executed, not merely asserted: `packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py` (Pillar 7) fails on a commercial import in the execution/admission spine, on the spine reaching attribution/qualification/trial-offer state, or on a concrete coin-charge implementation landing in this repository, and "avoid duplicate ledgers" is checkable in the same place (one money ledger, owned by Stronghold).
- Stronghold's ledger work (subscriptions, trials, attribution, settlement) lands in its own repo with engine-side conformance coverage, matching the ADR-100826-c0e1 precedent rather than inventing a second integration pattern.
- Cross-repo changes now have a governing citation: implementation PRs in either repo cite this record for ownership questions, the way PRs cite ADR-100826-c0e1 for charge identity.

## Out of scope

- Economic parameters: trial duration/credits (#2708), reward amount/economics (#2709), lifetime progression (#2710).
- Concrete schemas, index definitions or migration timing for the commercial ledger (Stronghold's, per SPEC-100826-c0e1's downstream-adapter pattern).
- Provider pricing, quota values or rate-limit numbers (ADR-085 out of scope, unchanged).
- The external interaction capability itself (#2703) and consent/account-conversion mechanics (ADR-084's track).

## Links

- Issue: #2711 (D4), epic #2704
- Sibling decisions: #2708 (D1), #2709 (D2), #2710 (D3)
- Implementation: #2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726; foundation #2703
- Contracts: #827 (coin identity, ADR-100826-c0e1), #718 (provider-quota ledger)
- Owner direction: epic #2704 issue body, 2026-12-06
