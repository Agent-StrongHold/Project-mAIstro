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
contracts: []
tests: []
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
- **A graph runtime with zero commercial dependencies.** No commercial SDK import, no balance read, no entitlement check inside graph execution or admission. The engine's spend governance (ADR-054/068/085 budgets and quota veto) is cost containment, not commerce; it reads usage evidence, never commercial balances.

**3. The event/API boundary is evidence out, money decisions in through contracts.** The engine emits canonical identity + usage evidence; commercial services consume that evidence through the protocol seams and decide everything monetary. Commercial state flows back only as: (a) adapter responses to protocol calls (receipts, per ADR-100826-c0e1), and (b) product-surface presentation. Graph runtime and admission never branch on commercial state; a trial offer is optional and never gates a transactional interaction (epic AC), and the external interaction capability (#2703) deploys independently of any commercial service.

**4. Source of truth and reconciliation.** The Stronghold commercial ledger is the sole source of truth for money. Reversals — refunds and chargebacks — are first-class commercial events that reconcile against the original qualifying evidence and can claw back pending or issued rewards; settlement that depended on reversed money is re-evaluated, not silently kept. Honesty semantics follow #718: missing or unreported evidence (e.g. a billing stream that omits an event class) is stated as missing, never treated as zero or as qualification. Drift between usage evidence and money settlement is surfaced to an operator/reconciliation owner; it is not auto-silenced in either direction.

**5. Privacy terms.** Referral attribution records commercial provenance separated from protected interaction payloads (#2717): stable attribution keys, minimal PII, tenant policy honored (#2716), and no inherited interaction data when a verified external identity converts to an account (epic AC — isolation, not inheritance). Reporting is privacy-safe by construction: aggregates and evidence references, not interaction transcripts. The PII-tier vocabulary of ADR-055 (Proposed; navigational) is the engine-side frame for what may cross the boundary.

**6. Idempotency terms.** Every money-moving operation carries a **server-generated** idempotency key naming its unit of work — the Run-scoped `charge_key` for engine spend (ADR-100826-c0e1), and server-generated attribution/qualification keys for referral settlement (#2723). A replayed or out-of-order billing event settles once; concurrent retries converge on one reward per qualifying new customer; **a client-supplied correlation id (`X-Request-ID` or any caller-chosen value) can never suppress, dedupe, or duplicate money movement.** Work arriving with no canonical key records unconditionally in the safe direction rather than dropping (same rationale as ADR-100826-c0e1).

**7. Cross-repository issue placement.** Engine repo (Project-mAIstro) hosts: substrate contracts (protocols, identity, evidence semantics), conformance suites proving adapters (as `test_coin_ledger_conformance.py` does today), and all graph/runtime concerns. Stronghold repo hosts: commercial service implementation — subscription, trial, attribution, qualification, settlement — including its schema/index migrations (per SPEC-100826-c0e1's downstream requirements). Epic #2704 remains the single coordination point; its implementation children (#2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726) and decision children (#2708, #2709, #2710) link back to this record.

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
| Ratify ownership/ADR, cross-repo issue placement and event/API boundaries | Decisions 1–3 and 7 carry the full ownership, placement and boundary terms; ratification is the owner's acceptance of this record |
| Define source of truth, reconciliation, privacy and idempotency | Decisions 4–6, complete |
| Link all affected M7 implementation issues | Links below: epic #2704, decisions #2708/#2709/#2710, implementation #2703, #2714, #2715, #2716, #2717, #2718, #2723, #2725, #2726, contracts #827/#718 |

Unresolved choices remain open by design (definition of done): trial duration/credits, reward economics, and lifetime progression are #2708/#2709/#2710's to resolve; no value in this record pre-commits them. Until this record is Accepted, nothing in it releases the affected children to implementation.

## Consequences

- Delivery children can now name their intended authority instead of guessing one — once the owner accepts this record: #2715/#2723 consume Stronghold's authoritative commercial services; #2717/#2718 record against Stronghold-owned stores fed by engine-emitted evidence; #2714/#2725/#2726 build on the identity/consent boundary without dragging money into it. Before acceptance, the epic's own ordering governs: no affected child starts.
- The engine gains a bright line it can enforce in review: commercial imports or balance reads in graph runtime are a boundary violation, and "avoid duplicate ledgers" becomes checkable (one money ledger, owned by Stronghold).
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
