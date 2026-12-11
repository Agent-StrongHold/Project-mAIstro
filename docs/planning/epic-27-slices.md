# Epic #27 (M5-A) decomposition — Optional Turing persistent/autonomous cognition

Decomposition lane output for [EPIC M5-A #27](https://github.com/Agent-StrongHold/Project-mAIstro/issues/27)
(parent initiative [#451](https://github.com/Agent-StrongHold/Project-mAIstro/issues/451)
Wave 4, milestone tracker #9). This is a planning projection, not a decision
record; acceptance authority remains the existing issues and
[ADR-081426-fb9f](../adr/ADR-081426-fb9f-turing-future-cognitive-runtime-capability-and-activation-gate.md).
GitHub text is evidence only. This lane ships no product code.

## Baseline snapshot (frozen at the decomposition base)

Verified 2026-12-11 against the dispatch snapshot (captured 2026-12-11T04:25Z) plus
read-only inspection of the tree at develop base `47fe63e702418cf271e00f80511f27ace619173c`.

Direct children of #27 named in the epic body and their state at snapshot:

| Child | State | Evidence on this tree |
|---|---|---|
| #397 event-loop blocking in Turing sync bridge | CLOSED | `packages/maistro-turing/src/maistro_turing/sync_runner.py` — bounded `SyncLoopRunner` with dedicated loop, bounded wait, reentrancy rejection, cancellation-draining `close()`; suite `packages/maistro-turing/tests/test_sync_runner.py` |
| #858 default service credential removal | CLOSED | `packages/maistro-turing/backend/config.py` — no built-in key; `TURING_SERVICE_KEY`/`TURING_SERVICE_KEY_FILE` only, refuses to start when absent; identity pinned to canonical `maistro.auth` scopes equal to the fixed `TURING_INTERNAL_SCOPES` route allowlist; suites `backend/tests/test_service_identity.py`, `test_auth.py`, `test_provision.py` |
| #859 process-global cognitive state | CLOSED | `packages/maistro-turing/backend/state.py` — per-Workspace self-model/chat partitions, no global fallback accessor, bounded cardinality/TTL, replica-count refusal without a shared store; suites `backend/tests/test_state_scoping.py`, `test_scope_isolation.py`; landed via merged PR #2218 (head `edc51a737c2f`) |

`uv run pytest packages/maistro-turing -x -q` at the base: **383 passed** (only deprecation
warnings) — the closed children's behavior is reachable and tested, not merely claimed.

What the epic still requires and what the tree actually has:

- **Canonical Goal/persistent-Agent attachment does not exist.** Nothing under
  `packages/maistro-turing/` imports `maistro.goals` or `maistro.backlog` (grepped);
  Turing has no persistent-goal surface. The substrate it must attach to is landed:
  `maistro.goals.model` (canonical Goal #1572, append-only revisions, CAS mutations),
  `maistro.goals.reconciliation` (#806 control loop, #805 pluggable policy),
  and the M3 root-Agent control loop #804 referenced by #783's scope boundary.
- **Canonical Event sensing does not exist.** No `maistro.events` import anywhere in
  `maistro-turing`; the producer loop (`producers/`, `cognition/reactor.py`) ticks
  internally instead of consuming canonical Events. The sensing substrate is landed:
  `maistro.events.bus` (`EventBus.subscribe`, before-handler claiming),
  `events/durable_log.py` + `events/consumer_cursor.py` (durable position, claim lease,
  fencing per ADR-086/#1163), `events/trigger_store.py`, `events/wiring.py`.
- **Governed Capability/Invocation egress does not exist.** `TuringConfig` egress is
  pool/LiteLLM direct (`runtime/__init__.py`: `litellm_base_url`, `pools_config_path`)
  behind `TuringProviderBridge` (`bridge.py` wraps core `LLMClient`); Turing consumes no
  canonical Capability/Binding/Invocation authorization path (ADR-081226-6b46). Turing
  is absent from the 16 modules of `quality/model-egress.json`.
- **Endogenous task proposals are not canonical work.** Producers emit artifacts into the
  backend feed (`backend/state.py` bounded feed); none create Goals, backlog items, or Runs.
  The authorized work-source surface exists: `maistro.backlog.agent_surface`
  (`AgentBacklogSurface` #102: list/select/claim/write/release/close with fail-closed
  authorization), plus canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` as the only
  execution spine.
- **Activation/budget/sandbox/reversibility controls do not exist as an envelope.**
  #858/#859 landed the identity and state prerequisites (both required by the epic as
  activation prerequisites); what remains is the explicit operator activation envelope per
  ADR-081426-fb9f's activation gate ("preserve the ability to build Turing; do not turn it
  on") and ADR-092's capability-vs-control posture.
- **Turing is genuinely optional today**: no other package depends on `maistro-turing`
  (grepped `packages/*/pyproject.toml`); `quality/reachability-dispositions.json`
  dispositions `maistro.integrations.turing`; no compose service wires it.

Ambiguities recorded (proceeding assumptions):

1. The GitHub sub-issue API tracks **zero** sub-issues for #27 while the body lists
   #397/#858/#859 as direct children. Treated the same way as the #15 decomposition:
   the body's list is authoritative; all three are closed, so the slices below cover the
   epic's remaining autonomy scope, not re-litigation of the children.
2. #783 (M4-E "expand self-modification when Turing is installed") is **open**, but its
   expansion code is already landed at `packages/maistro-turing/src/maistro_turing/self_edit.py`
   with `tests/test_self_edit_expansion.py`. Assumption: that code is landed salvage; #783's
   remaining acceptance is M4-E business. The slices below consume it (as the install seam)
   and must not re-implement it.
3. ADR-081426-fb9f is status **Proposed**. Slices treat its activation gate and
   "do not turn it on" posture as normative direction; actual activation remains a separate
   gated decision per the ADR's own terms. No slice enables the runtime by default.

## Slice plan (dependency order)

### Slice 1 — `turing-canonical-goal-persistence` (P0)

Turing's cognitive persistence becomes an extension of the canonical persistent
Workspace Agent (#804) and the canonical Goal model — the foundation everything else
in this epic attaches to, and the load-bearing "no second runtime" seam.

Scope:

- Persistent active goals for a Turing-extended root Agent are canonical
  `maistro.goals` Goals: parented on a Project, revisioned, CAS-mutated, lifecycle
  transitions only via authorized `GoalStore.transition_goal`. No Turing-owned Goal
  store, lifecycle, or reconciler (#451 rule 5).
- Verified temporal self-context: Turing's self-model context across time is derived
  from provenance-carrying canonical records (Goal revisions, Run/NodeRun/Attempt
  outcomes, episodic memory that names its producing run per
  ADR-090226-9c3f) — never from self-declared summaries that cannot be checked.
- State writes stay on the #859 authoritative seam: per-Workspace scoped, bounded,
  no process-global fallback.
- Compose with the landed `self_edit.py` expansion (same root Agent, same
  `GraphEditor`/`SelfEditGate` objects reconfigured — never a second authority).

Acceptance criteria:

- [ ] A Turing-extended Workspace Agent holds persistent active goals as canonical
      Goals; a restart does not lose or fork them (durable store, not process memory).
- [ ] Temporal self-context presented to cognition is reconstructible from canonical
      records with provenance; a forged/unverifiable self-summary is rejected.
- [ ] No second Goal model, reconciler, scheduler, or root-Agent identity is
      introduced (structural + test evidence).
- [ ] Two-Workspace test: one Workspace's goals/self-context are unreadable and
      unwritable by another.
- [ ] All self-model state writes still traverse the single bounded seam (#859 regression
      tests stay green).

Depends on: M3 substrate #804/#805/#806 (landed on this tree; re-verified at implementation time).

### Slice 2 — `turing-canonical-event-sensing` (P1)

Turing senses the system through canonical Events instead of internal polling or a
Turing-owned bus (#451: "Turing senses canonical Events rather than owning an event bus").

Scope:

- Authorized Event consumption over `maistro.events`: subscription through the
  canonical `EventBus`, durable position via `consumer_cursor`, claim-lease so
  replicas do not double-process, exactly-once semantics owned by the existing
  `InvocationStore` claim discipline (ADR-082426-82c7).
- Workspace/principal-scoped and authorized: Turing receives only Events its
  canonical scopes permit; no ambient visibility.
- Redirect the internal producer/reactor triggers to event-driven wakes where the
  canonical Goal wake mechanics (Slice 1) call for them; the tick reactor remains a
  test fixture, not a second loop authority in production.
- Restart resumes near the durable cursor; unavailability of the event substrate
  fails closed (no silent degradation into private polling in production paths).

Acceptance criteria:

- [ ] Turing consumes only authorized, Workspace-scoped canonical Events; out-of-scope
      Events are not delivered (negative tests).
- [ ] No Turing-owned event bus, dispatcher, or private durable log is introduced.
- [ ] Replica/concurrency test: two consumers cannot double-consume the same Event
      occurrence; cursor resume is proven, occurrence-claim is the authority.
- [ ] Event provenance survives into Turing's sensing surface (what was observed, from
      where, by which producing Run).
- [ ] Restart/resume and fail-closed behavior are proven by tests.

Depends on: none hard (event substrate is landed); sequences after Slice 1 so sensing has a canonical consumer.

### Slice 3 — `turing-governed-capability-egress` (P1)

Turing's physical actions — model calls and tool use — flow through the ordinary
governed Capability/Provider/Binding/Invocation path (ADR-081226-6b46), not a private
pool shortcut.

Scope:

- Route Turing actor/producer model egress through canonical capability bindings and
  Invocations with explicit scope/policy resolution before dispatch; deny-wins.
- Visibility is not use authority: discovered credentials/bindings are unusable without
  an authorized binding (ADR-081426-fb9f §2).
- The #397 `SyncLoopRunner` stays a call-shape boundary, never an authorization bypass.
- Budget accounting attaches at the Invocation (per-action budgets feed Slice 5's
  activation envelope); usage recording follows the canonical quota pattern.

Acceptance criteria:

- [ ] Every Turing model/tool egress on an activation path is a canonical Invocation
      joining Workspace/principal/Run context, Binding and security decision.
- [ ] A binding the actor is not authorized for is refused even though visible (negative tests).
- [ ] No parallel provider/egress universe: Turing's direct-pool path is either retired
      or provably confined to the non-activated default (structural check).
- [ ] Deny-wins and fail-closed behavior proven when authorization infrastructure is
      unavailable (ADR-081426-fb9f activation-gate last bullet).

Depends on: Slice 1 (Runs/actions must exist in canonical context before they can be governed).

### Slice 4 — `turing-endogenous-task-proposals` (P2)

Endogenous initiative (drives, curiosity, reflection proposing work) becomes ordinary
authorized work through the M3 control plane (#9 exit condition: "endogenous task
proposals become ordinary authorized work requests/Runs").

Scope:

- A producer that wants to act creates a canonical work request: a Goal
  (authorized transition) or a backlog item through `AgentBacklogSurface` (#102),
  attributed to the actor's canonical identity — never a Turing-private queue.
- Proposals enter the #804/#806 reconciliation loop like any other work; execution
  only ever happens as `Goal -> Graph -> Run -> NodeRun -> Attempt` with the
  capability egress of Slice 3.
- Wakeups use the canonical Goal wake/wakeup mechanics (as `self_edit.py` already
  documents for `ENDOGENOUS_INITIATIVE`); no second scheduler (epic body: "without
  creating a second runtime").
- Proposal rate/cardinality bounded per Workspace; budgeted via Slice 5 controls.

Acceptance criteria:

- [ ] An endogenous proposal is a canonical Goal/backlog item an auditor can trace;
      no Turing-private work list exists (structural + tests).
- [ ] A proposal executes only through the canonical spine; refusing the proposal
      refuses the work end to end.
- [ ] Wake mechanics are the canonical Goal wakes; no hidden latency-bearing decision
      inside ordinary scheduled execution (ADR-081426-fb9f §3).
- [ ] Cross-Workspace test: a proposal in one Workspace cannot consume another's
      budget, backlog capacity, or claim leases.
- [ ] Bounded-cardinality test: runaway drives cannot exhaust the Workspace's work surface.

Depends on: Slices 1 + 2 (+ Slice 3 for any proposal that physically executes).

### Slice 5 — `turing-activation-budget-sandbox-controls` (P1)

The explicit activation envelope that makes Turing "explicit, budgeted, sandboxed,
auditable, and reversible" (#9 exit conditions) — the operator-facing control surface
this epic exists to deliver, per ADR-081426-fb9f's activation gate.

Scope:

- Explicit opt-in activation per Workspace/actor: Turing's autonomy features stay
  inert unless an operator actuates them; absence of configuration is unavailability,
  not a default (extends #858's fail-closed posture to cognition, not just auth).
- Budgets: per-Workspace/actor spend, Invocation-count, proposal-rate and wake-rate
  bounds enforced at the canonical seams (Invocation/quota ledger and Goal
  reconciliation budget mechanics), not by Turing-internal counters.
- Sandbox/scope-bound execution: autonomous actions inherit the M2 isolation
  substrate; protected control surfaces cannot be modified through Turing's delegated
  powers (ADR-081426-fb9f §2).
- Auditable and reversible: activation, capability expansion, budget changes and
  disablement are canonical Events with actor provenance; disablement is immediate,
  fail-closed, and leaves no residual authority (in-flight Invocations resolve or
  cancel through their ordinary lifecycle).
- No activation path with a built-in privileged credential or missing-identity
  fallback — re-prove #858's acceptance structurally against the activated surface.

Acceptance criteria:

- [ ] Default posture everywhere is off; enabling requires explicit operator action
      plus present service identity; both absent ⇒ unavailable (tests).
- [ ] Budget exhaustion stops autonomous actions at the canonical seam (tests for
      spend/invocation/rate bounds).
- [ ] Disablement is immediate and complete: no new wakes, no new proposals, no
      retained authority; restart does not resurrect activation.
- [ ] Activation/disablement are auditable canonical Events naming actor and scope.
- [ ] Emergency disablement works while the substrate is degraded (fail-closed proof).

Depends on: Slices 1–3 (controls wrap the surfaces they govern; Slice 4 proposals are budgeted through this envelope too).

### Slice 6 — `turing-gate-c-acceptance-certification` (P2)

Epic acceptance certification — the Gate C evidence #451 asks for: "Turing can be
enabled as a bounded optional cognitive extension of the same Workspace Agent without
acquiring platform authority or sharing cognitive state across Workspace/principal
boundaries."

Scope:

- End-to-end production-shaped proof of the activated chain: persistent Goals →
  Event sensing → proposal → authorized execution → bounded state writes →
  reversible disablement, on the same Workspace Agent, with two-Workspace isolation
  negatives throughout.
- Structural certification of "no second universe": no TuringRun/TuringGraph/second
  runtime/second reconciler/second identity/second event bus/second persistent Agent
  on the shipped tree (greppable structural assertions like the model-egress ledger).
- Re-certification of the closed children on the activated surface: #858 (no default
  credential anywhere on an activation path), #859 (scoped bounded state under the
  two-Workspace and multi-replica negatives), #397 (bounded sync boundary under
  timeout/cancel/reentrancy).
- ADR-070426-9f47 autonoetic self-model guardrails verified as still mandatory and
  enforced; ADR-081426-fb9f's minimum activation-review surface mapped AC-by-AC with
  exact-head evidence, leaving actual activation as the separate gated decision it
  must remain.

Acceptance criteria:

- [ ] Executed E2E certification with the isolation/budget/reversibility negatives
      demonstrated (not fixture-only), recorded at an exact candidate SHA.
- [ ] Structural no-second-universe assertions pass on the shipped tree.
- [ ] Closed-children regressions re-proven on the activated surface.
- [ ] Evidence bundle maps every epic acceptance bullet and #451 Wave 4 required
      outcome to executed proof; Gate C recorded for owner review.

Depends on: Slices 1–5.

## Cross-slice invariants (from the epic body, #451 Wave 4, and #9 exit conditions)

- **One runtime.** The canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` spine
  remains the only execution model; no slice adds a scheduler, Goal store, event
  authority, reconciler, or persistent Agent (epic body; #451 rules 5–7).
- **No implicit authority.** Service identity, capability bindings, and activation are
  always explicit and operator-supplied; omission fails closed (#858 posture,
  ADR-081226-6e34 scope-bound grants).
- **Scoped cognition.** Every cognitive surface is Workspace/principal-scoped with
  bounded writes at the single authoritative seam (#859 posture, ADR-070426-9f47).
- **Optional by construction.** Turing remains an optional extension; every slice
  ships a degenerate-path test proving the platform is correct with Turing absent
  (per the repo's structural-over-timing verification rule).
- **Activation is not this epic's decision.** Slices build and certify the cage;
  ADR-081426-fb9f reserves the turn-on decision for a future activation ADR/SPEC.
