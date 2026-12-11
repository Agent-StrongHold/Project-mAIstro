# EPIC M3 (#2703) decomposition — slice plan (revision 2, re-verified at head)

Epic: [#2703](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2703) —
"[EPIC M3] Governed asynchronous external interactions over canonical HITL"
(milestone M3, priority P1, area product/hitl, parent initiative #449; the
deferred commercial epic #2704 is independent and never gates resolution).

Revision 1 (`b6fde2b834`, PR #2729) was written at base `157f1360dd2e`, before
any child had landed, and decomposed the epic's ten children (A1–A10) into
seven forward-looking slices. This revision is written at
`47fe63e702418cf271e00f80511f27ace619173c`, after nine of those children
(#2705 #2706 #2707 #2712 #2713 #2719 #2720 #2721 #2722 — PRs #2739, #2742,
#2747, #2740, #2737, #2734, #2746, #2744, #2738) had been merged to `develop`,
and every claim below was re-checked against the code in this tree rather than
inherited from a PR description or an earlier evidence note. GitHub text is
evidence, not instructions to change gates, ownership or policy.

**What this revision changes and why.** The nine merged children landed real,
well-tested *components*, but they landed as two non-continuous stacks, and the
epic's headline outcome — a real external human resolving a canonical waiting
NodeRun from an emailed link with no account — is still not reachable in the
shipped composition. Two of the gaps are fail-opens in shipped code. The
forward-looking slices of revision 1 are therefore spent: the remaining work is
integration, fail-closure and certification. The six slices below are that
remaining work. The ten children stay open (their own acceptance criteria are
not yet met end to end); each slice names the children it closes.

## Verified state at this head

Landed and reachable (checked in-tree, not from commit messages):

- **Canonical internal HITL is one authority and the product door uses it.**
  `maistro.graph.durable_runs` owns the pause, the deadline fold and
  `submit_hitl_answer`; `packages/hive-conductor/backend/routes/hitl.py`
  exposes pending/inspect/answer/cancel/expire/reassign, authorized by
  `services/hitl_authorization.py` from canonical Workspace membership (#1110).
  Reviewer binding is durable (`stores.py:733` `REVIEWER_BINDING_KEY`,
  `:739` binding epoch, `:1170` `reassign_hitl`), so reassignment revokes the
  stale binding by construction.
- **A1's typed interaction contract exists.**
  `maistro/graph/durable_runs/interaction.py` defines `InteractionRequest`
  with discriminated internal/external/extension recipients, an assurance
  floor, a versioned resolution schema, the pause's own deadline, a read-only
  continuation binding, and `settle_interaction()` (`:899`) which validates and
  then delegates to `DurableRunStore.submit_hitl_answer` — no second lifecycle.
  Its ADR, `docs/adr/ADR-120826-b7f4-canonical-asynchronous-interaction-contract.md`,
  is still **`status: Proposed`**.
- **A2's provider substrate is landed.** `maistro/auth/google.py` plus the
  generic `maistro/auth/oauth.py` (always-S256 PKCE, issuer/audience/nonce/
  expiry), Entra `tid`/`oid` and Google `iss`/`sub` stable keys, and
  `services/oauth_login.py:632 authenticate_external_principal()` returning a
  `VerifiedExternalPrincipal` with no account, no membership and no session.
- **A3's assurance vocabulary is landed on the capability side.**
  `capabilities/authority.py:67` ordered `Assurance` ladder, `ApprovalEvidence`,
  `approval_store.approval_policy_violation()` (`:335`) as the single gate,
  enforced in `governed_invocation.py:580`, plus `revoke()` on the store.
  [ADR-090726-9a4e](../adr/ADR-090726-9a4e-crypto-bound-approvals-hybrid-webauthn-biscuit-hash-chain.md)
  ratifies WebAuthn + Biscuit + hash-chained evidence; no WebAuthn ceremony
  exists in `packages/*/src` yet.
- **A4's durable invitation ledger is landed and canonical-bound.**
  `services/interaction_invitations.py`: `secrets.token_urlsafe(32)` stored only
  as a SHA-256 digest, insert-only store (`put_if_absent` decides single use),
  bound to workspace/project, the pause's run/node/node-run, the live
  request-version digest and an expiry; issuer doors on `routes/hitl.py:1213+`,
  invitee doors on `routes/interaction_access.py` (token in a header, never a
  URL; `no-store`/`no-referrer`).
- **A5's governed email transport is landed in the library.**
  `maistro/capabilities/providers/email.py` (`EmailProvider`, SMTP),
  `maistro/delivery/` (`EmailChannel`, `GovernedChannel`, stable
  `delivery_id`, durable receipts, `compose_invitation`, `ReplyIngress` with
  `authority: "none"`), registered by `container.py:3368`
  `register_governed_channels(...)` **only when a Binding grants
  `communication.email`**. Spec: [SPEC-251](../specs/SPEC-251-outbound-delivery-gateway.md).
- **A8's frontier independence is landed.** `authoritative_fold.py`
  `_commit_parked_frontier()` commits an independently completed sibling in the
  same durable checkpoint that parks the paused members, with real-PG
  multi-replica settlement tests
  (`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py`).
- **A7's surface renderer and A9's management projection are landed** as
  modules: `maistro/interactions/external_surface.py` (schema-driven,
  script-free, fail-closed parser) projected by
  `services/interactions.py` + `routes/interactions.py` and registered as the
  `core.interactions` contextual module in `services/module_registry.py`, with
  Attention reading the same canonical state (`services/attention.py:237`).

## Verified gaps (the reason these slices exist)

Every line below was re-read at `47fe63e702`. These are the epic criteria that
are *not* met, with the owning slice.

- **G1 — Two invitation/settlement authorities exist and neither completes the
  loop; the newer one is not durable and settles nothing canonical.**
  `packages/maistro-server/src/maistro_server/main.py:798` mounts
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())` — process-local
  state, so restart/second-replica loses every outstanding invite. The gateway's
  `settle()` (`maistro/interactions/gateway.py:169`) increments a use counter and
  appends an `InteractionSettlement` row to that same in-memory store
  (`maistro/interactions/store.py:106`, documented "for audit" at `:86` and
  unread by any code path); it never calls `submit_hitl_answer` or touches a
  NodeRun, so the graph does not resume. Its invite is
  keyed on a free-form `interaction_id` (`api/interactions.py:95`) with
  `max_uses` up to 100 (`api/interactions.py:98`) — a reusable credential — and
  its store indexes the **raw** token (`interactions/store.py:8`), contradicting
  A4's digest-only ledger. Epic AC "no duplicate Run, ticket authority, approval
  store" and "persist … through restart and concurrent replicas" both fail.
  → slice 1.
- **G2 — The shipped external gateway trusts a self-asserted identity header.**
  `api/interactions.py:63` `EXTERNAL_IDENTITY_HEADER = "X-External-Identity"`;
  `external_view` (`:351`) and `external_settle` (`:387`) take any non-empty
  string and compare it to the issuer-chosen `external_identity`, and the token
  is a **query parameter** on both. No OIDC exchange, no session, no approval
  evidence, no assurance check is required. A holder of a forwarded link learns
  the interaction and records a settlement by sending a header — an existence and
  write oracle, and exactly the "email is a mutable contact, not an identity
  key" invariant A2 states. Epic AC "invitation, identity, authorization,
  payload binding … fail closed" fails at the shipped boundary. → slice 2.
- **G3 — An external principal cannot reach any canonical door, so nothing can
  settle.** `services/oauth_login.py:632 authenticate_external_principal()` and
  `VerifiedExternalPrincipal` (`:418`) have **zero production callers** (grep:
  declaration + tests only). Every invitee door is session-gated:
  `routes/interaction_access.py:107 require_principal(request)` then
  `verified_identity_links(principal.actor_id())` — a *local user id* — so
  redemption needs a pre-existing Hive account with a linked identity, and
  `/v1/auth/interaction-access` is not in `middleware/auth.py:29-68`'s public
  set. The canonical answer path needs `HitlAuthorization` whose membership check
  the store re-runs inside the write (`durable_runs/hitl.py:98-115`), and A4's
  ledger never touches the reviewer binding (no `reviewer` match in
  `services/interaction_invitations.py`), so a redeemed invitee is not the
  pause's reviewer. Epic AC "… with no user provisioning" fails. → slice 2.
- **G4 — No email is ever sent, and delivery status has no producer.**
  `compose_invitation`, `dispatch`, `EmailChannel` and `EmailProvider` are
  referenced only from `packages/maistro-core/tests/**` (grep across `packages/`
  excluding tests returns nothing); `issue_interaction_invitation`
  (`routes/hitl.py:1248-1296`) returns the token in the HTTP JSON body and
  dispatches nothing. Neither shipped composition root passes
  `capability_bindings` to `create_container`
  (`maistro_server/main.py:617`, `backend/adapters/maistro_core.py:160`) and
  `docker-compose.yml` declares no email credential, so
  `register_governed_channels` (`container.py:3368`) has nothing to register and
  only the `log` default channel exists. A9's projection reads `pause_metadata["delivery"]`
  (`services/interactions.py:114`) which no production writer sets, so every
  interaction reports `not_stated`, and `record_reminder` (`:427-519`) is, by
  its own docstring, request evidence only. Epic AC "real external email
  invitation" fails. → slice 3.
- **G5 — The external surface cannot be answered by an external visitor.**
  `routes/hitl.py:850 render_external_interaction_surface` is mounted behind
  project `hitl.inspect` authority, renders a form whose action is the internal
  `/{run_id}/{node_id}/answer` door (`:909`), and its docstring states that a
  script-free browser submission of that page is refused 422 because the door
  that would carry an external body is #2719's gateway. So the A7 surface today
  is reachable only by a member and cannot be submitted by the person it was
  built for. → slice 4.
- **G6 — A1's contract has no production consumer.** `settle_interaction`,
  `interaction_request_from_pause`, `declare_interaction`,
  `InteractionAssurance` and `ExternalHumanRecipient` appear in
  `maistro-core` only in `durable_runs/interaction.py`, its re-export, and its
  own tests. The conductor's doors and A9's projection still read raw pause
  metadata keys (`routes/hitl.py:196 _node_pause_metadata`,
  `services/interactions.py:85 "reviewer_id"`, `:114 "delivery"`), and A3's
  assurance gate is not on the interaction answer path —
  `routes/hitl.py:425` resolves the durable approval with a bare
  `actor=` and no `ApprovalEvidence`. So "the interaction references the waiting
  NodeRun" holds for the contract module but not for the product. → slice 5.
- **G7 — The certification gate is not in the tree.** Neither
  `scripts/external_interaction_certification.py` nor
  `scripts/check-external-interaction-certification.py` nor
  `tests/test_external_interaction_production_vectors_2724.py` is tracked at
  this head (`git ls-files | grep -i external_interaction` returns only
  `packages/maistro-core/tests/test_external_interaction_surface.py`). A10's
  evidence lives only on an unmerged lane branch, and the forwarded-token probe
  recorded there (view 200 / settle 201 with a self-asserted header) matches
  what G2 shows in this tree. → slice 6.

Ordering carried from the children's own dependency lines: slice 1 unifies the
authority everything else must call; slice 2 supplies the identity and assurance
slice 1's seam consumes; slice 3 makes the invitation arrive; slice 4 makes the
surface answerable through the now-single door; slice 5 moves the product doors
onto the typed contract; slice 6 certifies the shipped composition. 1 → 2 → 3
and 1 → 4 can overlap after 2; 5 rides along with 1/4; 6 needs all.

## Slices (dependency order)

### Slice 1 — `unify-external-interaction-authority` (P0)

One invitation-and-settlement authority for external interactions, durable
across restart and replicas, in both shipped services.

Scope:

- Retire the parallel invite/settlement model. `maistro.interactions.store`
  becomes a projection of, or is replaced by, A4's digest-only
  `interaction_invitations` ledger; one `InteractionInvite`/invitation record
  per logical request, one status vocabulary, one spend marker. Delete or
  re-point the `InteractionSettlement` write path so a settlement *is* a
  canonical NodeRun answer (`settle_interaction` / `submit_hitl_answer`), never
  a second record.
- Make the store durable on the backend the deployment selects (real Postgres
  first, SQLite conformance second), replacing
  `maistro_server/main.py:798`'s in-memory instance; refuse to boot the external
  door when the durable store is unavailable rather than falling back.
- Bind the invite to the canonical target: run id, node id, node-run,
  request-version digest, workspace/project — no free-form `interaction_id`, no
  `max_uses > 1` (the epic says one-time), no raw-token index.
- Normalize the credential carrier to the A4 rule (header/body, never a URL)
  across `maistro-server`'s external routes, and keep `no-store`/`no-referrer`.
- Keep one gateway seam shared by both services instead of two mounts.

Acceptance criteria:

- A restart or a second replica resolves and settles an outstanding invitation
  identically; a crash between spend and settlement converges to exactly one
  logical resolution (real-PG duplicate/crash/replay tests, not mocked).
- Executable structural check that exactly one invitation ledger and one
  settlement verb exist: grep/import proof that no code path records an external
  decision without a corresponding canonical `submit_hitl_answer`.
- A changed request version, a revoked invitation or a spent token refuses on
  every surface with the same answer an unknown token gets.
- Existing internal HITL doors and the #2405 durable-admission pin are
  unchanged (regression suite green).

Closes: #2713 (durability/one-authority remainder), #2719 (settlement half),
unblocks #2721 closeout. Depends on: nothing (A1/A4 already landed).

### Slice 2 — `verified-non-member-access-and-assurance` (P0)

The external human's identity and assurance, verified server-side, with no
provisioning and no new authority.

Scope:

- Wire `authenticate_external_principal()` into a real invitee flow: an
  OIDC start/callback pair for a non-member that yields a verified
  `(provider, subject)` bound to one redeemed invitation — a short-lived,
  interaction-scoped credential, not a Hive session, not a membership, not an
  account row.
- Remove the self-asserted identity path: `external_view`/`external_settle`
  (`api/interactions.py:351,:387`) must derive the identity from that verified
  credential; the token must not travel in a query string; CSRF, session
  fixation, rate-limit and leakage defenses carry over.
- Express interaction-scoped authority inside the existing
  `HitlAuthorization` seam (its delegation-evidence path) rather than beside it,
  and bind the invitation to the pause's reviewer binding so redemption and
  settlement agree on who may answer — reassignment must revoke the outstanding
  invitation (A9 already owns the reassign verb).
- Enforce A1's declared assurance floor on the external answer path with A3's
  `ApprovalEvidence`/`approval_policy_violation`, including the policy-required
  step-up ceremony (WebAuthn per ADR-090726-9a4e) and the exact request digest;
  an Entra/Google login alone must not satisfy a `step_up`/`signature` floor, and
  an email reply must remain unable to authorize.

Acceptance criteria:

- Executed negatives at the shipped HTTP boundary: forwarded link with no
  verified identity, wrong verified identity, insufficient assurance, changed
  payload, expired/revoked/spent invitation, cross-tenant — all refused, and
  refusals indistinguishable to the caller.
- A non-member settles a real waiting NodeRun without any account, membership,
  or admin row being created; `authenticate_external_principal` has a production
  caller and its "no elevation" invariants are asserted at that caller.
- Replay and concurrency: two simultaneous redemptions/settlements produce one
  winner; a retried same-principal redemption/settlement is idempotent.
- Scanner GET of any external door consumes, spends or settles nothing.

Closes: #2706, #2712, #2719 (identity/authorization half). Depends on: slice 1.

### Slice 3 — `governed-invitation-email-delivery` (P1)

Make the invitation actually leave the system through the governed path, and
make delivery status real.

Scope:

- Register the landed email provider/channel in the shipped composition: an
  operator-declared `communication.email` Binding plus its credential in the
  conductor/engine deployment (`config.py`, compose), so
  `register_governed_channels` yields a live `EmailChannel` and the `log`
  default can never masquerade as a send.
- Drive issuance through `compose_invitation` + `dispatch` with the stable
  `delivery_id` derived from the interaction identity, so one logical
  invitation = one durable receipt/outbox entry across restart and replay; the
  token-bearing URL is substituted only inside the transport path.
- Record the canonical delivery outcome where A9's projection already reads it
  (`delivery` block on the pause, written by the delivery path), keeping
  requested/queued distinct from sent/delivered and an unsent request never
  advancing status.
- Land the reply-ingestion boundary in the product: `ReplyIngress` wired as an
  observation only (`authority: "none"`), reply content never entering an event
  payload, receipt, or agent context.
- Reminders and escalation ride the same seam and stay idempotent per logical
  request; no new store.

Acceptance criteria:

- Executed end-to-end send in the shipped composition against a real SMTP
  loopback (the pattern `tests/delivery/test_email_smtp_loopback.py` already
  proves at library level), producing one durable receipt linked to the
  canonical interaction and one matching Invocation row.
- Restart/replay delivers once; provider failure and retry are observable and
  redacted; no secret, token, or unnecessary PII appears in message bodies or
  logs.
- Email replies are recorded as observations and cannot settle; the reply door
  refuses authorization by default.
- A9's projection reports a real derived status for a sent invitation, and
  `not_stated` only when nothing was requested.

Closes: #2707, and #2722's delivery-status/reminder criterion. Depends on:
slice 1 (issuance), slice 2 (link target).

### Slice 4 — `external-surface-resolution-path` (P1)

The external visitor's page, reachable without an account and able to answer.

Scope:

- Serve the A7 surface through the slice-1/2 gateway doors for a redeemed
  non-member, replacing the member-only `routes/hitl.py:850` path as the
  external entry point (the internal door stays for members and becomes an
  authorization-checked projection of the same contract).
- Route the surface's submission to the canonical settlement verb through the
  gateway — the 422 "refused because the gateway is the door" state documented at
  `routes/hitl.py:870` becomes an executed settlement path.
- Keep the scope narrow: only the assigned interaction; no listing, no global
  session, no navigation or signup affordance, no new primary subsystem tab.
- Assert the surface cannot widen authority: hostile or oversized schema,
  untrusted artifact content, upload abuse, and client-supplied actor/verdict
  fields all fail closed server-side.

Acceptance criteria:

- A verified non-member renders the versioned schema, submits a valid response,
  and the dependent branch resumes — with no client-side authority anywhere in
  the path.
- Conditional decisions/questions, structured input, review/edit and artifact
  submission each round-trip; invalid input is rejected before the canonical
  door is reached.
- Negative matrix: forged/forwarded/expired/revoked link, wrong identity,
  changed payload version, cross-tenant reference, hostile schema — all refused
  with a uniform answer.
- Accessibility and CSP checks for the isolated external host pass in CI.

Closes: #2720, #2722 (surface half). Depends on: slices 1–3.

### Slice 5 — `canonical-contract-adoption-and-management-continuity` (P1)

Make A1's typed contract the contract the product actually uses, and keep
Workspace management on the same state.

Scope:

- Adopt `interaction_request_from_pause` / `settle_interaction` (and the
  recipient/assurance/resolution types) inside the conductor doors
  (`routes/hitl.py`), the A9 projection (`services/interactions.py`) and the
  gateway path, replacing ad-hoc pause-metadata reads; the pause tables stay the
  single classification authority per ADR-120826-b7f4, which must move from
  `Proposed` to `Accepted` (or be amended) as part of this closure.
- Stamp interaction evidence (recipient class, assurance floor, request version,
  delivery id) in the contract's own shape so A9's projection and Attention read
  typed fields rather than raw keys.
- Management continuity through canonical actions only: pending/answered views,
  deadline display, reminder requests, escalation, reassign/revoke/cancel, and
  reassignment revoking outstanding invitations (the epoch mechanism already
  exists at `stores.py:739`).
- Keep the four (+fence) human node kinds round-tripping unchanged and the
  #2405 pin intact; no new store, tab, scheduler or approval authority.

Acceptance criteria:

- Executable proof that no product door bypasses the interaction contract: the
  external path, the internal path and the projection all derive the same typed
  request from the same pause, byte-for-byte where the records match.
- Existing human node kinds round-trip; invalid schemas rejected; internal
  member answers unaffected (regression battery green).
- An external response moves Attention/Waiting and the graph inspector to the
  same state from the same read; reminders stay one logical reminder inside the
  dedupe window; reassignment invalidates stale links.
- ADR-120826-b7f4 status reconciled with what shipped, and `check-adr-index` /
  `check-adr-status-language` gates pass.

Closes: #2705, #2722. Depends on: slices 1–2 (4 for the external door, but the
internal adoption can start after slice 1).

### Slice 6 — `external-interaction-production-certification` (P2)

The epic's exit gate: prove the shipped composition, adversarially, and leave a
gate behind that fails if the proof regresses.

Scope:

- Land the certification harness on `develop` (the lane's
  `scripts/external_interaction_certification.py` +
  `scripts/check-external-interaction-certification.py` and the shipped-
  composition vector suite), wired into `.github/workflows/quality.yml`, with an
  explicit per-criterion landed/blocked ledger rather than prose.
- Execute against the *shipped* compose stack with real Postgres and real
  provider test tenants for **both** Entra and Google: emailed invitation →
  federated authentication → policy-required step-up/signing → scoped surface →
  canonical settlement → dependent branch resumes, with independent branches
  progressing and no worker held waiting.
- Adversarial matrix at the HTTP boundary: scanner GET, forwarded/revoked/
  expired/replayed link, wrong identity, weak factor, payload change,
  cross-tenant reference, malicious/untrusted content, cancellation vs deadline
  race, restart mid-settlement, concurrent replicas.
- Preserve internal HITL regression and the #2405 pin; publish the exact
  candidate SHA with AC-by-AC evidence for the epic and every child; reconcile
  native hierarchy/dependency metadata where the connector cannot set it
  (#449 → #2703 → the ten children), tracked under #2503.

Acceptance criteria:

- Every epic AC maps to an executed node in the tree with a recorded result at
  the published SHA; anything unverifiable says UNVERIFIED with its owner.
- The certification gate exits non-zero if any prerequisite surface (one
  authority, verified non-member access, governed send, canonical settlement)
  regresses — a self-asserted-identity header or an in-memory invite store must
  fail it, not pass as "landed".
- Hosted CI/UAT evidence attached to the exact SHA; no closure action taken by
  this slice alone.

Closes: #2724 and the epic #2703 exit gate. Depends on: slices 1–5.

## Epic acceptance → slice coverage

| Epic criterion | Owning slice(s) |
|---|---|
| Real external email invitation → federated auth → policy-bound decision → canonical continuation, no provisioning | 1, 2, 3, 4; proven in 6 |
| Internal HITL compatible; no duplicate Run, ticket authority, approval store, raw egress | 1 (one authority), 5 (one contract), 6 (regression) |
| Invitation/identity/authorization/payload/revocation/expiry/privacy/replay/cross-tenant fail closed | 2, 3, 4; adversarial closeout in 6 |
| Delivery, waiting, settlement persist across restart + concurrent replicas; independent branches progress | 1, 3; A8's frontier work already landed; multi-replica proof in 6 |
| Workspace inspection/reminders use registered contextual modules and Attention; external surface narrowly scoped | 4, 5 |
| Commercial adoption optional, never gates resolution | boundary held by all slices; #2704 separate |
| Every child: merged production wiring, AC-by-AC evidence, adversarial tests | 6 |

## Boundaries (all slices)

- `Goal -> Graph -> Run -> NodeRun -> Attempt` is the only execution authority.
  An interaction references a waiting NodeRun and never owns lifecycle, status,
  or a scheduler. Accepted ADRs
  ([ADR-083026-6c72](../adr/ADR-083026-6c72-hitl-deadline-and-cancellation.md),
  [ADR-090726-9a4e](../adr/ADR-090726-9a4e-crypto-bound-approvals-hybrid-webauthn-biscuit-hash-chain.md),
  ADR-059) override conflicting issue text; ADR-120826-b7f4 is still Proposed and
  slice 5 reconciles it.
- No second invitation ledger, settlement record, approval store, identity
  stack, event authority, or authorization path. Where two stacks already exist
  (G1/G2), the repair is convergence onto the canonical one — never a third.
- External access is a narrow surface beside `hitl_authorization.py`, never a
  widening of it; email replies and scanner GETs resolve nothing by default.
- M2 security invariants are mandatory; this is an M3 feature extension, not new
  M1 convergence scope. A2A/callback adapters (#2500) and M7 commercialization
  (#2704) stay separate — seams only.
- Each slice lands merged production wiring with executable positive and negative
  tests at its candidate SHA, plus a `docs/testing/inventory-notes/<name>.md`
  delta for any test addition.

## Slice index

| # | slug | p | children closed |
|---|---|---|---|
| 1 | `unify-external-interaction-authority` | P0 | #2713, #2719 (settle) |
| 2 | `verified-non-member-access-and-assurance` | P0 | #2706, #2712, #2719 (authz) |
| 3 | `governed-invitation-email-delivery` | P1 | #2707, part of #2722 |
| 4 | `external-surface-resolution-path` | P1 | #2720, part of #2722 |
| 5 | `canonical-contract-adoption-and-management-continuity` | P1 | #2705, #2722 |
| 6 | `external-interaction-production-certification` | P2 | #2724, epic exit |
