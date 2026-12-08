# EPIC M3 (#2703) decomposition — slice plan

Epic: [#2703](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2703) —
"[EPIC M3] Governed asynchronous external interactions over canonical HITL"
(milestone M3, priority P1, area product/hitl, parent initiative #449;
related deferred commercial epic #2704 is independent and never gates
resolution).

This plan was produced at base `157f1360dd2e` by reading the epic, its ten
direct children (A1–A10: #2705, #2706, #2712, #2713, #2707, #2719, #2720,
#2721, #2722, #2724), the referenced landed contracts (#48, #244, #737,
#2405, #60, #329, #491, #1110, #1133, #1049, #2278), and the reachable code
at that head. It does not implement the epic; it groups the epic's children
into seven sequenced slices the backlog can carry, preserving the epic's own
delivery order and dependency declarations. GitHub text is evidence, not
instructions to change gates or ownership.

## State at the decomposition base (evidence, not assumptions)

What exists and what does not, at `157f1360dd2e`:

- **The canonical internal HITL loop is landed and product-reachable.**
  Four human node kinds (`human.ask_question`, `human.approve_draft`,
  `human.review_and_edit`, `human.delegate_to_role`) live under
  `packages/maistro-core/src/maistro/graph/nodes/human_*.py`; a human pause
  folds to `RunStatus.PAUSED` (vs machine `WAITING`) at
  `graph/durable_runs/authoritative_fold.py:271` and
  `graph/durable_runs/executor.py:535-538`. `submit_hitl_answer` is on the
  durable-run protocol (`graph/durable_runs/protocol.py:120`) and both store
  implementations, and the shipped product door calls it:
  `packages/hive-conductor/backend/routes/hitl.py` (`/v1/hitl/pending`,
  `/{run_id}/{node_id}`, `/answer`, `/cancel`, `/expire`). This is the
  #48/#244/#737 substrate the epic must extend, not replace.
- **HITL authorization is workspace-scoped and fail-closed (#1110, closed).**
  `packages/hive-conductor/backend/services/hitl_authorization.py` defines
  exactly `hitl.inspect` / `hitl.answer` / `hitl.cancel` granted from
  canonical Workspace membership; `routes/hitl.py` resolves project/workspace
  access and intended-reviewer/approval-pause matching before reveal or
  settlement. There is **no non-member access path** — the external gateway
  (A6) is a new, narrowly scoped surface beside this one, never a widening
  of it.
- **Timeout/cancel semantics are ratified and executed (#737, closed).**
  [ADR-083026-6c72](../adr/ADR-083026-6c72-hitl-deadline-and-cancellation.md)
  (Accepted): a durable HITL deadline is an absolute boundary and one
  canonical write settles it; `/expire` and `/cancel` exist in the shipped
  router. The external contract (A1) must ride these semantics, including
  late-response-after-settlement refusal.
- **In-process approval waits are converged in shipped wiring (#2405,
  closed).** The library baseline `InboxApproval` still awaits an
  `asyncio.Event`
  (`packages/maistro-core/src/maistro/capabilities/providers/approval_inbox.py:52`),
  but the shipped self-repair composition admits durable waiting-human
  NodeRuns instead:
  `packages/hive-conductor/backend/services/capabilities_wiring.py:101`
  ("admits durable waiting-human NodeRuns; it must not await InboxApproval")
  via `maistro.capabilities.durable_hitl_approval.admit_self_repair_approval`.
  A1 must not regress this pin, and no slice may reintroduce an in-process
  wait as an external resolution path.
- **Exact-payload approval binding exists; assurance step-up does not.**
  `maistro/capabilities/approval_store.py` carries `DurableApproval` with a
  derived `request_digest` (SHA-256 over the exact effect payload,
  `approval_request_digest` at line 27) and requires a non-empty verified
  actor on terminal resolution. SPEC-101826-1836 fixes approval payload
  bytes. [ADR-090726-9a4e](../adr/ADR-090726-9a4e-crypto-bound-approvals-hybrid-webauthn-biscuit-hash-chain.md)
  (Accepted) ratifies WebAuthn presence + Biscuit delegation + hash-chained
  evidence, but no `webauthn`/`biscuit` implementation exists under
  `packages/*/src` at this head (grep verified). A3's policy-required
  step-up and exact-payload signing is therefore real implementation work
  on the ratified architecture, not a rebuild of #329's digest binding.
- **Federated identity substrate is landed for Entra only (#491, closed).**
  Generic OIDC with always-S256 PKCE and issuer/audience/expiry/nonce
  validation: `packages/maistro-core/src/maistro/auth/oauth.py`; Entra
  specialization with immutable `tid`/`oid` external keys:
  `maistro/auth/entra.py` and
  `packages/hive-conductor/backend/services/entra_oauth.py`,
  `oauth_login.py` (ADR-059 / SPEC-183). **No Google provider exists**
  (grep for `google` under `maistro/auth/` and the hive OAuth services
  returns nothing). Registration is fail-closed policy
  (`services/registration_policy.py`, #313) with atomic single-use tokens —
  the pattern A4 invitations must follow. A2 must add Google as a provider
  specialization of the same generic mechanism and must distinguish
  verified external principal from account/member/entitlement: today every
  successful OAuth login issues a normal member session, which is exactly
  what an external interaction must **not** do.
- **The governed effect path is the only delivery substrate (#55/#1133,
  closed).** Capability → Provider → authorized Binding → canonical
  Invocation with durable backend-selected stores
  (`maistro/capabilities/`, `events/pg_stores.py`, `events/outbox.py`
  `SqliteEventOutbox` + dead-letter). **No email/SMTP/notification provider
  exists** in production code (grep verified): A5 is a new governed
  communication capability on this seam, with durable receipt/outbox —
  never raw provider egress from a route or node.
- **Attention and the module registry are landed; contextual extraction is
  not.** `packages/hive-conductor/backend/services/attention.py` (#1049,
  closed) already projects paused human work into prioritized
  Attention/Waiting from canonical records; `services/module_registry.py`
  provides host-owned module/representation/action registration with
  fail-closed compatibility errors. #2552 (full first-party registration)
  and #2555 (contextual extraction) remain **open** M3-E work; A7/A9 must
  consume those contracts and must not create a parallel registry, store,
  or primary subsystem tab. #2278 (closed) already pins the rule that UI
  approvals are projections over canonical state, not a second backend.
- **No external-interaction code exists.** Grep for
  `external_interaction` / `external_principal` / invitation-token lifecycle
  under `packages/*/src` finds only registration-policy and unrelated hits.
  All ten children are open with no landed production wiring; the sibling
  decomposition `epic-2704-slices.md` (M7) sequences its hooks behind these
  same children.
- **A2A/callback protocol adapters are separate work (#2500, open).** The
  epic explicitly keeps them out: A1 provides extension seams in the
  interaction contract; no slice here implements an A2A wire adapter or a
  second ticket authority.

Epic-level ordering constraint carried into this plan (from the children's
own dependency lines): A1 gates everything; A3 needs A1+A2; A4 needs A1+A2;
A5's adapter contract can start after A1 but its integration needs A4's
issuance; A6 needs A1+A2+A3+A4 (+#1110 boundaries); A7 needs A1 (+#2552/
#2555 contracts) and integrates against A6; A8 needs A1+A3 and the canonical
#48/#244/#737/#1898/#1133 seams, so it can proceed in parallel with the
invitation/gateway waves; A9 needs A1+A5+A4+A8 (+#1049/#2278/#2552/#2555);
A10 needs all nine.

## Slices (dependency order)

### Slice 1 — `canonical-async-interaction-contract` (P0)

A1 (#2705): amend the existing graph/HITL contracts so a graph node can
request typed input/approval from an internal **or external** human, with
recipient, assurance requirements, resolution schema, deadline and
continuation carried on the canonical waiting NodeRun. The interaction
references the waiting NodeRun and never owns execution.

Scope:

- Extend the HITL pause/answer contract (not a new lifecycle): typed
  interaction request, recipient descriptor (internal principal or
  external-contact placeholder), policy-required assurance level, versioned
  resolution schema, absolute deadline per ADR-083026-6c72, and continuation
  reference. Reuse `DurableApproval`/durable-run records where suitable.
- Extension seams for future agent/system callbacks (A2A #2500 stays
  separate protocol work); no callback authority lands here.
- Round-trip the four existing human node kinds unchanged; internal
  `routes/hitl.py` behavior and the #2405 durable-admission pin must not
  regress.
- Branch independence and timeout/cancel contract demonstrated on the
  durable executor: an unanswered external request never blocks independent
  branches; expiry/cancel settle canonically and refuse late responses.

Acceptance criteria (from #2705):

- Contract supports internal/external humans and extension seams for
  agent/system callbacks.
- Existing human node kinds round-trip; invalid schemas rejected.
- No second lifecycle or store authority (executed structural check, not
  prose).
- Branch independence and timeout/cancel contract demonstrated with
  restart-safe tests.

Depends on: nothing (unblocks all other slices).

### Slice 2 — `external-principal-identity-assurance` (P1)

A2 (#2706) + A3 (#2712): verified non-member external principals through
Entra and Google OIDC, and the assurance/exact-payload policy that governs
what such a principal may decide. Grouped because assurance policy consumes
the identity evidence model directly (A3 depends on A2), and both amend the
same ADR-059/SPEC-183 + ADR-090726-9a4e boundary.

Scope:

- A2: amend ADR-059/SPEC-183; add Google as a specialization of
  `maistro.auth.oauth` (no parallel auth stack); stable external keys
  `(tid, oid)` for Entra and `(iss, sub)` for Google; email is mutable
  contact, never an identity key or recipient-binding proof. Distinguish
  verified principal / registration / membership / entitlement: an unknown
  identity gets interaction-scoped access only — no account, member, or
  admin creation, no normal `hive_session` member issuance.
- A3: server-side policy floors independent of delivery channel: trusted
  IdP authentication evidence (amr/acr or equivalent), freshness, authority,
  separation of duties; policy-required step-up (WebAuthn/signing per
  ADR-090726-9a4e) over the exact request digest from
  `approval_store.approval_request_digest`; revocation checks. Entra/Google
  login alone never implies MFA or artifact-bound approval; default email
  reply can never authorize.

Acceptance criteria (from #2706, #2712):

- Real provider integration verifies issuer/audience/signature/nonce/state/
  PKCE/expiry and permitted tenant; recipient binding cannot rely on email
  alone.
- Unknown identities get only interaction-scoped access; collisions,
  account linking, replay and provider failure tested.
- Server checks policy floors, freshness, authority and separation of
  duties; validates exact request digest and revocation; weak/unknown
  claims fail closed.
- Tests prove wrong actor, insufficient assurance and changed payload
  cannot approve.

Depends on: slice 1.

### Slice 3 — `invitation-lifecycle-governed-delivery` (P1)

A4 (#2713) + A5 (#2707): one-time invitation tokens and governed email
delivery. Grouped because A5's integration consumes A4's issuance (the
epic's delivery order pairs them), while A5's adapter contract work can
start as soon as slice 1 lands.

Scope:

- A4: cryptographically random opaque tokens stored hashed (reuse the
  atomic single-use pattern from `services/registration_policy.py`); bind
  tenant, target recipient, interaction, request version, expiry;
  revoke/reissue; no leakage in logs/referrers. The link is an invitation,
  not identity proof. GET/scanner-safe: redemption is atomic, after
  identity verification (slice 2), with safe retry and concurrent-replay
  refusal.
- A5: email-first communication capability on the canonical
  Capability → Provider → Binding → Invocation path (#55/#1133): stable
  delivery id, durable receipt/outbox (reuse `events/outbox.py` patterns),
  observable retries/failures, redaction per the general redactor/Sentinel
  PII filter. Extension interface designed for SMS/Slack/Teams without
  implementing them. No raw provider egress; no secrets in messages/logs;
  email replies cannot settle by default; no duplicate logical invitation
  on restart.

Acceptance criteria (from #2713, #2707):

- GET and scanners never consume/approve; atomic redemption after identity
  verification; concurrent redemption/replay refused; forwarded link
  grants no authority; expiry/revocation/version changes invalidate
  outstanding access.
- Real email delivery with invitation link; retries and delivery failures
  observable; no duplicate logical invitation on restart.
- No secrets or unnecessary sensitive data in messages/logs; no raw
  egress; email replies cannot settle by default.

Depends on: slice 1 (adapter contract), slice 2 (redemption identity
binding); A4 issuance gates A5 integration.

### Slice 4 — `scoped-gateway-external-surface` (P1)

A6 (#2719) + A7 (#2720): the minimal interaction-specific API/session and
the schema-driven external UI. Grouped as the external reveal/settlement
surface; A7's UI contract work can start after slice 1 and integrates
against A6.

Scope:

- A6: minimal interaction-scoped API/session beside (never widening)
  `routes/hitl.py` + `hitl_authorization.py`: no global listing, no general
  workspace authorization, no new broad sessions or membership. Validate
  invitation (slice 3), external identity (slice 2), assurance policy and
  exact payload (slice 2) before reveal and before settlement; canonical
  approval and Warden/Sentinel boundaries apply. CSRF, session fixation,
  rate limiting, token-leakage defenses tested.
- A7: isolated external host rendering the versioned resolution schema
  from slice 1 via the adaptive representation contracts (#2552/#2555):
  approval, clarification, structured input, review/edit, artifact
  submission. Accessible, validates input server-side, handles uploads and
  untrusted content safely; no subsystem page in main navigation; no
  account-signup prerequisite; no client-side authority; hostile schema
  cannot widen scope.

Acceptance criteria (from #2719, #2720):

- Authorized non-member sees only the assigned interaction; forged,
  forwarded, cross-tenant, revoked or expired links fail closed.
- CSRF, session fixation, rate limiting and token leakage tested; no new
  broad sessions or membership.
- Real accessible UI renders versioned schema, validates input, supports
  conditional decisions/questions, safely handles uploads/untrusted
  content; no client-side authority; scope cannot widen by hostile schema.

Depends on: slices 1–3 (+#2552/#2555 representation contracts for A7).

### Slice 5 — `canonical-settlement-continuation` (P1)

A8 (#2721): settle an externally resolved interaction through the durable
canonical graph continuation — the epic's core execution guarantee. Can
proceed in parallel with slices 3–4 once slices 1–2 land, because it
consumes the contract and assurance evidence, not the gateway; full E2E
certification waits for slice 7.

Scope:

- Validate typed response and signed assurance evidence (slice 2), then
  settle through the canonical NodeRun answer/resume path
  (`submit_hitl_answer`, #48/#244/#737/#1898 seams) — never a second ticket
  lifecycle. Atomic settlement/continuation or transactional outbox with
  idempotent consumption on real PostgreSQL (#1133 durable stores).
- Deterministic timeout/cancel races per ADR-083026-6c72: one canonical
  write settles; late external responses cannot revive settled execution.
- Request-version change invalidates stale approvals (digest binding from
  `approval_store.py`); independent branches proceed; no worker held
  waiting on an external human.

Acceptance criteria (from #2721):

- PG multi-replica duplicate and crash tests prove exactly one logical
  resolution and continuation.
- Timeout/cancel races deterministic; independent branches proceed; no
  worker held waiting.
- Request change invalidates stale approvals.

Depends on: slices 1–2 (canonical #48/#244/#737/#1898/#1133 seams already
landed).

### Slice 6 — `workspace-interaction-management` (P2)

A9 (#2722): project-scoped contextual management of external interactions
through registered Workspace modules and Attention — a projection over the
same canonical state the graph inspector shows, never a duplicate store.

Scope:

- Contextual module (per #2552/#2555 contracts, #2278 projection rule) for
  pending/answered external interactions, delivery status, deadlines,
  reminders, escalation, reassign/revoke/cancel — all through canonical
  governed actions with server reauthorization.
- External responses update existing Attention/Waiting
  (`services/attention.py`, #1049) without a duplicate store; reminders
  idempotent; reassignment revokes stale invitation links (slice 3);
  no new primary subsystem tab.

Acceptance criteria (from #2722):

- Authorized users manage through canonical actions; external response
  updates existing Attention/Waiting without duplicate store.
- Reminders idempotent; reassignment revokes stale links; no new primary
  subsystem tab.

Depends on: slices 1, 3, 5 (+#1049/#2278 landed; #2552/#2555 contracts).

### Slice 7 — `external-interaction-certification` (P2)

A10 (#2724): end-to-end production certification and adversarial security
closeout — the epic's exit gate. No new feature scope; proves the shipped
composition.

Scope:

- Exercise deployed email invitation → Entra **and** Google verification →
  scoped UI → policy-required signing → canonical response → real graph
  continuation, using shipped composition and real PostgreSQL; provider
  test environments or explicitly documented live certification.
- Adversarial matrix: cross-tenant, weak factor, payload change, wrong
  identity, scanner GET, malicious inputs, cancellation, restart/replay/
  race, revoked/forwarded links — all fail safely; internal HITL regression
  preserved (including the #2405 durable-admission pin).
- Publish exact candidate SHA and CI/UAT evidence, AC-by-AC for the epic
  and every child; reconcile native hierarchy/dependency metadata where
  the connector cannot set it (tracked under #2503: #449 → #2703;
  #2703 → #2705, #2706, #2707, #2712, #2713, #2719, #2720, #2721, #2722,
  #2724).

Acceptance criteria (from #2724 and the epic):

- Real external email invitation → federated authentication → policy-bound
  decision → canonical graph continuation, with no user provisioning.
- Existing internal HITL paths remain compatible; no duplicate Run, ticket
  authority, approval store, or raw provider egress.
- Invitation, identity, authorization, payload binding, revocation,
  expiry, privacy, replay and cross-tenant security fail closed.
- Delivery, waiting and settlement persist through restart and concurrent
  replicas; independent branches progress.
- Workspace inspection/reminders use registered contextual modules and
  Attention; external surface narrowly scoped.
- Commercial adoption optional, never gates resolution (#2704 independent).
- Every child has merged production wiring, AC-by-AC evidence and
  adversarial tests; exact SHA and CI/UAT evidence published.

Depends on: slices 1–6 (all nine implementation children).

## Epic acceptance → slice coverage

| Epic criterion | Owning slice(s) |
|---|---|
| Email invitation → federated auth → policy decision → canonical continuation, no provisioning | 2, 3, 4, 5; proven end-to-end in 7 |
| Internal HITL compatibility; no duplicate Run/ticket/approval/egress authority | 1 (contract pin), 5 (canonical settlement), 7 (regression) |
| Invitation/identity/authorization/payload/revocation/expiry/privacy/replay/cross-tenant fail closed | 2, 3, 4; adversarial closeout in 7 |
| Durable delivery/waiting/settlement across restart + replicas; branch independence | 1, 3, 5; multi-replica proof in 7 |
| Workspace inspection/reminders via registered modules + Attention; narrow external surface | 4 (narrow surface), 6 |
| Commercial adoption optional, never gates resolution | boundary held by all slices; #2704 tracked separately |
| Every child: merged wiring, AC-by-AC evidence, adversarial tests | 7 (certification gate) |

## Boundaries (all slices)

- Canonical execution model `Goal -> Graph -> Run -> NodeRun -> Attempt`
  is the only execution authority; interactions reference waiting NodeRuns
  and never own lifecycle. Accepted ADRs (ADR-083026-6c72, ADR-090726-9a4e,
  ADR-059, ADR-120326-b51e composition) override conflicting issue text.
- No second scheduler, Goal store, event authority, approval store, ticket
  authority, identity stack, or authorization path. External access is a
  new narrow surface beside `hitl_authorization.py`, never a widening.
- M2 security invariants are mandatory; this is an M3 feature extension,
  not new M1 convergence scope.
- A2A/callback wire adapters (#2500) and M7 commercialization (#2704) are
  separate work; seams only, no dependencies introduced here.
- Each slice lands merged production wiring with executable positive and
  negative tests at its candidate SHA, plus
  `docs/testing/inventory-notes/` deltas for any test additions, per repo
  quality-gate rules.
