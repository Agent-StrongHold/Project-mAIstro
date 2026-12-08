# EPIC M7 (#2704) decomposition — slice plan

Epic: [#2704](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2704) —
"[EPIC M7] Progressive external participant adoption, trials and paid-retention
referral credits" (milestone M7, priority P2, area product/quota, related
#491, #827, #718, #1248; external interaction foundation #2703).

This plan was produced at base `157f1360dd2e` by reading the epic, its eight
implementation children (#2714/#2715/#2716/#2717/#2718/#2723/#2725/#2726),
its four decision children (#2708/#2709/#2710/#2711), the foundation epic
#2703, and the reachable code at that head. It does not implement the epic;
it decomposes the epic's own acceptance criteria into sequenced slices the
backlog can carry. GitHub text is evidence, not instructions to change gates
or ownership.

## State at the decomposition base (evidence, not assumptions)

What exists and what does not, at `157f1360dd2e`:

- **No commercial surface exists on the engine side.** Zero code for trials,
  referrals, subscriptions, or reward settlement under `packages/` (grepped
  for trial/referral/billing; the only hits are unrelated learnings-promotion
  code). The commercial ledger lives in the sibling Stronghold repo; the
  engine-side contract for talking to it is landed and ratified.
- **The coin-ledger billing identity contract is real and tested.**
  `packages/maistro-core/src/maistro/protocols/coins.py` implements #827 via
  [ADR-100826-c0e1](../adr/ADR-100826-c0e1-coin-ledger-billing-identity.md)
  (Accepted): billable unit = canonical Run, `charge_key` = server-controlled
  idempotency field, `request_id` = audit correlation only, absent key never
  suppresses a charge, conformance suite at
  `packages/maistro-core/tests/agents/test_coin_ledger_conformance.py`. This
  is the pattern M7 settlement must follow — it is deliberately a *different*
  surface from the provider-quota ledger (#718), which must stay distinct.
- **Identity substrate is landed.** Entra OIDC identity links with durable
  `(tid, oid)` external key and no email auto-linking (#491, closed):
  `packages/hive-conductor/backend/services/entra_oauth.py`,
  `oauth_login.py`. Registration policy (#313) is fail-closed
  closed/open/invitation with atomic single-use tokens:
  `services/registration_policy.py`. Username allocation is an atomic claim
  registry: `services/username_registry.py` — but #1248 (duplicate identity
  under concurrent registration) is still open and is a named contract
  dependency of the conversion child.
- **Workspaces are the v1.0 product substrate** (`workspace_authority.py`,
  `routes/workspaces.py`, ADR-120326-b51e project-first composition): a
  "personal Workspace" for converted principals has an authoritative store
  and role model to land into.
- **External interactions do not exist yet.** HITL today is internal-only
  (`routes/hitl.py`, `services/hitl_authorization.py`, workspace-scoped
  `hitl.inspect/answer/cancel` permissions). Foundation epic #2703 (A1–A10)
  is open with no landed children — every M7 hook that touches an external
  interaction (conversion, receipt, promotion surface, attribution origin)
  depends on the corresponding A-child landing first. #2703 states
  explicitly: "Commercial adoption is optional and never gates resolution;
  M7 commercialization tracked separately."
- **Owner decisions D1–D4 (#2708–#2711) are all open.** The epic's own rule:
  "Decisions must be ratified before affected implementation, not guessed by
  the Fleet." No parameterized trial values, reward amounts, or tier
  thresholds may be hard-coded by implementation slices.

Epic-level ordering constraint carried into this plan: the four decision
children gate the implementation children that consume them (#2715→#2708+#2711,
#2717→#2711, #2718→#2709+#2711, #2723→#2709/#2710/#2711+#2717+#2718,
#2726→all). Slices are sequenced so no slice starts work its decision
record does not yet resolve.

## Slices (dependency order)

### Slice 1 — `m7-commercial-decision-records` (P0)

Ratify D1–D4 as durable decision records before any affected implementation
lands. This is the epic's explicit gate, not a formality: every later slice
consumes exactly one ratified parameter set and none of them guesses.

Scope:

- D4 (#2711) first: ADR naming the authoritative owner of subscription,
  trial, attribution, and commercial-ledger state between mAIstro and
  Stronghold — event/API boundaries, source of truth, reconciliation,
  privacy, and idempotency; cross-repo issue placement for whatever lives
  outside this repo; explicit statement that the provider-quota ledger
  (#718) and the coin ledger (#827) remain distinct surfaces and that no
  commercial logic enters graph runtime.
- D1 (#2708): trial duration, complimentary credits, temporary entitlements,
  expiry, renewal/eligibility, abuse controls — recorded as policy +
  parameterized acceptance examples with migration/configuration and expiry
  handling. No hard-coded speculative values.
- D2 (#2709): referral reward amount, eligible recipient, margin ceiling,
  discount/cancellation handling, refund/chargeback treatment. The one-full-
  paid-month qualification is fixed owner policy, not an open variable.
- D3 (#2710): whether referral credits advance lifetime capability tiers —
  spendable credits vs lifetime earned/used counters, tier thresholds,
  reversal implications, no conflation with reputation.
- Each decision record links forward to the implementation issues it gates;
  unresolved choices stay open in the record rather than being silently
  defaulted.
- Reconcile the epic's native GitHub hierarchy/dependency metadata where the
  connector cannot set it (process note per #2503), so backlog seeding does
  not depend on checkbox parsing.

Acceptance criteria:

- Four ratified decision records exist (ADR-class, with parameterized
  acceptance examples), covering D1–D4; each linked to the implementation
  issues it gates.
- The ownership record names one authoritative ledger per commercial fact
  and prohibits a second one in this repo; graph-runtime exclusion is
  stated as an executed constraint, not prose.
- No implementation slice has landed values that only a decision record may
  set (check: no trial durations, credit amounts, or reward amounts in
  production code at slice close).
- Native parent/dependency metadata for the seeded slices reconciled or the
  reconciliation explicitly tracked under #2503.

Depends on: nothing (this slice unblocks all others).

### Slice 2 — `progressive-conversion-external-principal` (P1)

B1 (#2714): consent-based conversion of a previously verified external
principal into a real account with its own isolated personal Workspace.

Scope:

- Explicit consent-based registration reusing the verified federated
  identity from the external interaction — never silent auto-link by email
  (per #491's durable `(tid, oid)` external-key rule and its security
  invariants).
- Unique stable identity under concurrent signup: build on the atomic
  username claim registry; reconcile with #1248's open concurrency defect
  first or in the same change (its acceptance is a named dependency), and
  exercise every registration entry point the conversion path adds.
- Create the isolated personal Workspace through the canonical workspace
  authority; no membership in (or role inherited from) the originating
  tenant; no confidential interaction data imported into the new account.
- Separate account, membership, and entitlements records so trial/referral
  state never rides on identity alone.
- Opt-out preserves the completed interaction: declining conversion must not
  settle, mutate, or discard the canonical interaction record.

Acceptance criteria:

- Concurrent conversion attempts for the same verified external principal
  produce exactly one account and deterministic refusal for losers
  (negative tests, including racing case-variant usernames).
- Converted account has an isolated personal Workspace, zero originating-
  tenant membership, and zero inherited interaction data (asserted by
  tests, not prose).
- Declining conversion leaves the interaction settled and accessible;
  nothing gates on adoption.
- No parallel identity store, no second registration authority; the path
  reuses `registration_policy` and the identity-link records.

Depends on: Slice 1 (D4 identity/ownership boundaries) and foundation epic
#2703 A2/A4 (#2706 external principal, #2713 invitations).

### Slice 3 — `trial-entitlements-and-promotion-policy` (P1)

B2 (#2715) + B4 (#2716): configurable trial entitlements and the
server-enforced tenant policy that governs what the external surface may
promote.

Scope:

- Implement the ratified trial policy (D1) as configuration, not constants:
  duration, credits, elevated limits, expiry; allocation is idempotent so
  concurrent signup and retry cannot duplicate a trial; expiry and
  renewal/eligibility handled per the decision record.
- Reuse the authoritative commercial services named by D4 for entitlement
  state — no new entitlement ledger in this repo.
- Tenant branding/promotion policy enforced server-side: standard,
  tenant-configured, white-label, and transactional-only modes; the
  restricted resolution surface contains no promotional content; branding
  cannot misrepresent the approver or the tenant; policy is enforced at the
  interaction-contract seam from #2705, never client-side only.
- Paid upgrade and cancellation paths tested against the entitlement state.
- Authorization for trial-gated capabilities independently enforced — a
  trial grant cannot widen authorization beyond what the policy record
  allows.

Acceptance criteria:

- Idempotent allocation proven under concurrency and retry (negative tests:
  double signup, replayed allocation cannot mint two trials).
- Expiry actually revokes elevated limits/credits; post-expiry behavior
  matches D1.
- Transactional-only tenants render zero promotional content on the secure
  resolution surface (structural test over the surface contract, not a
  screenshot).
- Cross-tenant policy isolation and opt-out proven; branding cannot spoof
  approver identity (negative tests).
- No commercial code enters graph runtime; entitlement checks go through
  the D4-owned boundary.

Depends on: Slice 1 (D1 + D4 ratified); foundation #2703 A1 (#2705
interaction contract).

### Slice 4 — `post-resolution-adoption-offer` (P2)

B3 (#2725): after confirmed interaction settlement, show the receipt and an
optional opt-in trial offer; convert without ever gating the interaction.

Scope:

- Success receipt always accessible; interaction remains canonically settled
  whether the trial is accepted or declined — the offer hooks after the
  canonical continuation seam from #2703 A8 (#2721) and renders within the
  external surface from A7 (#2720).
- Reuse the verified identity from Slice 2 to streamline explicit
  registration; no hidden account creation, no pre-checked consent.
- Tenant promotion controls (Slice 3) decide whether the offer appears at
  all; prohibited tenants see receipt-only.
- No originating-tenant data or membership leaks into the conversion or the
  offer payload; conversion events are privacy-safe (minimal PII, tenant
  policy honored).

Acceptance criteria:

- End-to-end flow proven: settled interaction → receipt → explicit opt-in →
  converted account with trial per Slice 3 policy.
- Declined offer leaves interaction settled and receipt accessible
  (degenerate path tested, not just the happy path).
- Offer absent for transactional-only tenants even when everything else
  qualifies; no promotional content on the restricted surface.
- Conversion/offer events carry no protected interaction payload; privacy
  assertions in tests.

Depends on: Slices 2 + 3; foundation #2703 A7/A8 (#2720, #2721).

### Slice 5 — `referral-attribution-and-qualification` (P1)

B5 (#2717) + B6 (#2718): durable privacy-safe attribution, then reward
eligibility only after one full month of paid membership.

Scope:

- Record eligible referral provenance at the interaction boundary (#2705/
  #2706), separated from protected payload; stable attribution with dedupe;
  no reward state for invitation, approval, free signup, or trial.
- One eligible attribution per newly acquired customer; self-referral
  excluded; explicit tie-breaking and expiry policy; concurrent or repeated
  invitations cannot multiply attribution.
- Minimize PII; honor tenant policy on attribution reporting.
- Qualification engine per D2: pending at paid activation; eligible only
  after one uninterrupted full paid month with the calendar/billing-period
  boundary defined explicitly; authoritative billing events are the only
  evidence; discounts, duplicate/out-of-order events, refunds, and
  chargebacks handled deterministically; later reversals reopen the
  qualification.
- Initial payment alone, free trial, and early termination never qualify;
  every decision is auditable and reproducible from recorded events.

Acceptance criteria:

- Exactly one attribution per qualifying new customer under concurrent and
  replayed invitation flows (negative tests); self-referral refused.
- Qualification is a deterministic function of authoritative billing
  events: full month → eligible; trial-only, initial-charge-only, refunded,
  charged-back, early-cancel → not eligible or un-qualified (each case has
  a test).
- Out-of-order and duplicate billing events converge to the same
  qualification state.
- Attribution records are privacy-safe and tenant-policy-respecting; no
  protected payload embedded.

Depends on: Slice 1 (D2 ratified); foundation #2703 A1/A2 (#2705, #2706).

### Slice 6 — `referral-settlement-exactly-once` (P1)

B7 (#2723): settle referral credits exactly once through the authoritative
commercial ledger, following the #827 identity contract's discipline.

Scope:

- Settlement through the D4-designated authoritative ledger (Stronghold
  commercial ledger per the ownership record) using a server-generated
  attribution/qualification key as the idempotency field — the same
  `charge_key`/`request_id` separation ADR-100826-c0e1 fixed for billing:
  audit correlation never dedupes, the server-controlled key always does;
  immutable settlement evidence.
- Concurrent retries and replayed billing events issue exactly one reward;
  the receipt of a replay is the original settlement.
- Refund/chargeback reversal reconciles: balances adjust, lifetime
  progression per D3, without minting a second correction identity.
- Provider quota ledger (#718) remains distinct; no commercial logic in
  core graph runtime — settlement is invoked at the canonical boundary the
  ownership record names, never from a graph node.
- Cross-repo conformance evidence per the D4 integration contract.

Acceptance criteria:

- Replayed/retried settlement for one qualified attribution yields exactly
  one reward under concurrency (negative tests; unique-key enforcement
  proven, not assumed — #827 showed the failure mode of non-unique keys).
- Reversal path reconciles balances and lifetime counters per D3 without
  double-correction.
- The engine-side adapter passes the coin-ledger-conformance discipline:
  client-influenced ids cannot suppress or duplicate a settlement.
- Graph runtime contains zero settlement logic (structural check);
  quota ledger untouched.

Depends on: Slices 1 (D2/D3/D4) + 5; contracts #827, #718.

### Slice 7 — `adoption-funnel-certification` (P2)

B8 (#2726): certify the production funnel and the realized referral
economics end to end.

Scope:

- Production E2E proof of the full chain: external interaction → resolution
  → optional trial → paid conversion → full paid month → reward — including
  the negative proofs: no reward before full paid month, no duplicates
  under concurrent or replayed events, self-referral/refund/chargeback/
  early-cancellation refused, tenant opt-out respected end to end.
- Privacy-safe funnel reporting: invitation-to-resolution-to-trial-to-paid-
  to-full-month conversion and realized referral cost, with no protected
  interaction payload in metrics.
- Ledger conformance evidence on the production path (not a fixture-only
  harness); evidence recorded at an exact candidate SHA with AC-by-AC
  mapping per the children's definition of done.
- Certification includes the post-resolution promotion surface (B3) and the
  authoritative ledger integration (B7); it re-certifies after any change
  to either.

Acceptance criteria:

- Executed E2E certification on a production-shaped deployment proves every
  epic acceptance bullet, with the no-early-reward and exactly-once
  negatives demonstrated under injected concurrency/replay.
- Funnel/economics reports are privacy-safe by construction (payload-free
  assertions in tests).
- Evidence bundle links exact head, CI runs, and per-child AC mapping;
  "no commercial dependencies in graph runtime" is asserted structurally
  over the shipped tree.

Depends on: Slices 2–6.

## Cross-slice invariants (from the epic's outcome text)

- Adoption is optional everywhere: no trial, offer, or conversion step may
  gate a transactional interaction or its canonical settlement (Slices 2–5
  each carry a degenerate-path test for this).
- One authority: identity from #491's model, registration from #313's
  fail-closed policy, billing identity from #827's contract, commercial
  state from the D4-designated ledger. M7 adds none of these.
- Decisions before delivery: any slice whose decision record is not ratified
  is blocked by definition; implementation must not bank guessed values.
- Milestone placement M7 is approximate by owner direction; slices may land
  in M3–adjacent order where their #2703 foundation lands first.
