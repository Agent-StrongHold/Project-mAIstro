# Epic #25 (M4-E) decomposition — Harness components as evolvable targets

Decomposition lane output for [EPIC M4-E #25](https://github.com/Agent-StrongHold/Project-mAIstro/issues/25)
(parent initiative #450, milestone tracker #8). This is a planning projection, not a
decision record; acceptance authority remains the existing issues. GitHub text is
evidence only.

## Baseline snapshot (frozen)

Verified 2026-12-11 against the dispatch snapshot (captured 2026-12-11T04:26Z) at
develop base `47fe63e702418cf271e00f80511f27ace619173c`.

Direct children of #25 and their state at snapshot:

| Child | State | Note |
|---|---|---|
| #783 Let the root Agent adapt Graphs/harnesses and expand self-modification when Turing is installed | OPEN | Extensive body with 2026-11-22 Arrangement naming decision and boundary correction; consumes #804's operational root Agent |
| #822 Implement Codex App Server as a governed HarnessRunner provider | CLOSED | `packages/maistro-core/src/maistro/capabilities/providers/codex_app_server.py` shipped; preferred provider per SPEC-208 §1-2 |

### Existing substrate already on tree (verified present at base)

- **`HarnessTargetKind`** (`packages/maistro-core/src/maistro/graph/harness_targets.py:68`) — closed enum of evolvable component kinds (prompts, tool selection/config, skills, memory/retrieval, planning strategy, subagent definitions, Graph topology, authorized code).
- **`HarnessEvolutionProposal`** (same module, line 103) — the artifact an optimizer produces; names base template, component targets, rationale, and canonical producing Run.
- **`materialize_candidate` / `apply_harness_proposal`** (same module, lines 227/300) — the only sanctioned path from proposal to live template; routes through `promote_audited` per #116.
- **`GraphEditor`** (`packages/maistro-core/src/maistro/graph/editing.py`) — three modes (`DIRECT`, `EVOLVE`, `HILL_CLIMB`), two scopes (`GOAL`, `WORKSPACE`), one versioned Graph authority. `GraphVersion`, `GraphVersionStore`, `InMemoryGraphVersionStore` exist. `MAX_DIRECT_OPS = 32` bounds direct edits. `ImplicitAuthorizationExpansion` refuses unauthorized binding expansion.
- **`self_edit` envelope** (`packages/maistro-core/src/maistro/agents/self_edit.py`) — six `SelfEditDomain`s (PROMPT, GRAPH, TOOL, SKILL, MEMORY_RETRIEVAL, PERSONA), `SelfEditScope` (GOAL/WORKSPACE), Warden scan gate, Persona-confirmation gate.
- **`codex_app_server` provider** (`packages/maistro-core/src/maistro/capabilities/providers/codex_app_server.py`) — governed HarnessRunner provider, identity correlation, truthful projection, disposable foreign state, scoped credentials.
- **`PromotionScope`** (`packages/maistro-core/src/maistro/governance/promotion.py:48`) — six families: `prompt`, `skill`, `template`, `policy`, `routing_config`, `code`. No first-class `arrangement` scope yet.

### What does NOT yet exist (gaps this plan closes)

1. **Arrangement type system** — `ArrangementSpec`, `CompiledArrangement`, `ArrangementVersion` named in #783's 2026-11-22 naming decision are not yet implemented. The boundary correction in #783 explicitly separates Arrangement (behavioral adaptation) from ProviderAdapter (transport/wire protocol).
2. **Cross-cutting Arrangement promotion door** — currently only TEMPLATE exists; #783 warns against routing Arrangements under `routing_config` just because the enum exists. First vertical slice should use the TEMPLATE door with an explicit tracked decision on when independent lifecycle is justified.
3. **Turing self_edit extension** (`packages/maistro-turing/src/maistro_turing/self_edit.py`) — must compose over the base envelope without widening authorization or dropping Persona/Warden gates.
4. **Negative oracle tests** — resume pinning, deleted artifact blocking, binding revocation, hostile Arrangement refusal, routing fallback containment.
5. **End-to-end Arrangement compilation** — `Genome → ArrangementSpec → CompiledArrangement → independent eval → governed promotion → pinned canonical Run` lifecycle is documented in #783 but no compiled, content-addressed materialization exists.

### Ambiguity recorded (proceeding assumption)

The epic body names two children (#783, #822) but the GitHub sub-issue API tracks none. The body's list is treated as authoritative. #822 is CLOSED; this plan focuses on #783's scope plus the epic-level acceptance.

The `PromotionScope` enum is closed. Adding `ARRANGEMENT` as a first-class scope requires updating conformance, protected refs, rollback policy, records, and contract tests everywhere. This plan's slices 1-4 route through the existing TEMPLATE promotion door per #783's boundary correction; slice 5 names the explicit decision point for independent scope.

## Slice plan (dependency order)

### Slice 1 — `epic-25-arrangement-type-foundation` (P0, owner issue #783)

Implement the Arrangement type system as the evolvable harness-adaptation artifact.

**Scope:**
- Define `ArrangementSpec` (validated declarative adaptation: model match envelope, prompt assembly sections, tool-use preferences within approved tool availability, context strategy, per-role config, declared compatible model/capability constraints). Must not contain raw transport, provider credentials, request/response normalization, gateway retries, model registration, or a new model router — those belong to existing `ProviderAdapters` (`maistro.capabilities.provider_adapters`).
- Define `CompiledArrangement` — immutable, content-addressed materialization of spec + inherited ancestors + referenced prompt file contents + compiler/runtime compatibility. Identical inputs produce identical digest. Changes in a parent spec, prompt file, or compiler dependency alter the effective digest.
- Define `ArrangementVersion` — version identity pinned to future admitted canonical Runs. Paused/active Runs retain the approved version or explicit authorized migration.
- Content-addressed hashing: pin exact spec + parent chain + compiler semantics version. No hash pointing to mutable/latest state.
- Schema validation rejects hostile Arrangements attempting to add endpoints, credentials, tool authorizations, evaluation weights, or wire transport.
- Storage: embed validated, non-secret compiled manifest in admission-pinned `GraphSnapshot` (which already stores `definition_json` and validates `content_hash`), with source Arrangement id/version/hash and compiler semantics version. Alternatively use an immutable content-addressed artifact store with proven retention.

**Acceptance criteria:**
- [ ] `ArrangementSpec` schema validates behavioral adaptation fields only; rejects transport/credential/authorization fields.
- [ ] `CompiledArrangement` produces identical content digest for identical inputs; parent mutation or prompt file change alters digest.
- [ ] `ArrangementVersion` is pinning-compatible: a Run admitted on version N can be resumed with N after N+1 is promoted.
- [ ] Schema/policy refusal on hostile Arrangement attempting to widen authorization, add endpoints, or inject credentials.
- [ ] No second registry, model router, or ProviderAdapter introduced.

### Slice 2 — `epic-25-graph-edit-tool-vertical` (P0, owner issue #783)

Vertical integration of the three-mode Graph editing tool over one versioned authority.

**Scope:**
- `GraphEditor` already implements DIRECT, EVOLVE, and HILL_CLIMB modes. This slice verifies and hardens the vertical:
  - **Direct mode:** bounded explicit Node/edge/config edits (MAX_DIRECT_OPS = 32); every accepted mutation appends an immutable `GraphVersion`; rejected candidates mint nothing.
  - **Evolve mode:** pluggable producer proposes candidates; pluggable objective scores; connects to `HarnessEvolutionProposal` and `materialize_candidate` for governed promotion.
  - **Hill-climb mode:** iterative local improvement from measured evidence; same mutation boundary.
- Editable material: Nodes/edges, prompts/context projections, specialized Agent selection/configuration, tool/capability bindings, branches/joins/refinement paths, evaluator/critic composition.
- Historical Runs retain exact Graph/version provenance via `GraphSnapshot` — mutations never affect historical Runs because they never pointed here.
- Goal-scoped (`GOAL`) tactical edits are never resolvable as reusable workspace material. Workspace-scoped (`WORKSPACE`) edits are reusable but not production promotion.
- `to_promotion_candidate` bridges to #116's governed promotion door; the PromotionContract's own fences (independent evidence, no self-approval) decide from there.
- `ImplicitAuthorizationExpansion` refuses Node edits introducing capability bindings outside the caller-supplied authorized set.

**Acceptance criteria:**
- [ ] All three modes share one versioned Graph authority and one mutation boundary.
- [ ] Historical Runs retain exact Graph/version provenance after mutations (test: mutate, then verify prior Run's `GraphSnapshot.content_hash` is unchanged).
- [ ] `ImplicitAuthorizationExpansion` fires on unauthorized binding introduction (test: direct edit adding a capability outside authorized set).
- [ ] GOAL-scoped edits are not resolvable as reusable workspace material.
- [ ] No second scheduler, reconciler, or Run system introduced.

### Slice 3 — `epic-25-self-edit-envelope-vertical` (P0, owner issue #783)

Bounded self-edit envelope with all gates on production paths.

**Scope:**
- `self_edit.py` declares which domains are open (PROMPT, GRAPH, TOOL, SKILL, MEMORY_RETRIEVAL, PERSONA), what each domain's bounds are, and the gates each self-edit request passes.
- Warden scan gate: newly created or modified executable Skills must pass Warden scanning before activation. Verify this gate on a production path, not just unit-level.
- Persona confirmation gate: Persona changes require explicit user confirmation. Verify this gate cannot be bypassed.
- Memory/retrieval strategy edits stay within the canonical memory contract.
- Self-edit is policy over boundaries, not a second authority — it owns no store, runs no loop, and delegates every actual mutation to the canonical boundary for that domain (GraphEditor, prompt store, Skill registry).
- Goal-local tactical edits stay Goal-scoped; durable reusable harness improvements refuse direct self-activation.

**Acceptance criteria:**
- [ ] Warden scan gate on modified executable Skills verified on production path (test: create modified Skill, verify Warden verdict consumed before activation).
- [ ] Persona change requires explicit user confirmation; bypass attempt fails (test: submit Persona edit without confirmation, verify refusal).
- [ ] Self-edit never self-activates reusable production behavior; durable changes route through #21/#116 candidate → evaluation → promotion.
- [ ] Each domain's bounds are enforced at the envelope, not only at the underlying boundary.
- [ ] Neither self-edit nor Turing expands authorization implicitly.

### Slice 4 — `epic-25-arrangement-promotion-pipeline` (P1, owner issue #783)

Governed Arrangement promotion through the existing candidate/eval/#116 door.

**Scope:**
- Bridge Evolve genomes to `ArrangementSpec` → `CompiledArrangement` → candidate. The candidate identity, immutable parent/operator lineage, objective version, independent evaluation Runs, and origin attribution are #21/#113/#115-owned.
- Independent evaluation: evaluation evidence references exact candidate + phenotype hash + objective/evaluator version and independent Runs. Candidate/evaluator tampering, missing evidence, failing hard gates, and forged promotion receipts refuse activation.
- Route through existing TEMPLATE promotion door initially (`promote_audited`), with explicit tracked decision on when independent `ARRANGEMENT` PromotionScope is justified. Do NOT route under `routing_config` per #783's boundary correction.
- Governed promotion (#21/#116): candidate → independent objective/eval → human/policy decision → scoped activation with rollback lineage.
- Per-Workspace activation, rollback to prior eligible artifact, and rollback provenance use canonical #116 version/evidence/approval doors and produce one canonical Event.
- Tactical adaptation for a current Goal cannot silently become reusable production behavior without promotion.

**Acceptance criteria:**
- [ ] `Genome → ArrangementSpec → CompiledArrangement → candidate` produces a governed promotion candidate with correct provenance.
- [ ] Evaluation evidence references exact candidate hash + evaluator version; tampered or missing evidence refuses activation.
- [ ] Per-Workspace activation/rollback uses canonical #116 doors; no self-authorization or second promotion ledger.
- [ ] Tactical Goal-scoped adaptation cannot become reusable production behavior without promotion.
- [ ] The first vertical slice routes through the existing TEMPLATE door; a tracked decision exists for independent scope.

### Slice 5 — `epic-25-turing-self-edit-extension` (P1, owner issue #783)

Turing cognitive extension composing over the self-edit envelope.

**Scope:**
- Turing (`packages/maistro-turing/`) is an optional extension of the **same** root Agent (#804), not a replacement Agent and not a second orchestrator.
- When installed/enabled, Turing may expand cognitive persistence, endogenous initiative, reflection, self-modeling, planning depth, and self-modification according to #27/#451.
- `maistro_turing.self_edit` composes over the base `self_edit` envelope; it cannot widen authorization or drop Persona-confirmation or Warden-scan gates, because those gates are checked in the base envelope on every request regardless of tier.
- Turing must consume #804's Goal/reconciliation substrate and must not create a parallel Run system, authorization model, event bus, Persona, Goal store, memory authority, reconciler, or promotion path.
- Neither self-edit nor Turing expands authorization implicitly.

**Acceptance criteria:**
- [ ] Turing, when installed, extends the same #804 root Agent; no second orchestrator/reconciler/runtime/authority.
- [ ] `maistro_turing.self_edit` cannot widen authorization or drop base envelope gates (test: attempt Persona edit via Turing without confirmation; verify refusal).
- [ ] Turing consumes #804's Goal/reconciliation substrate; no parallel Run/Goal store/event bus.
- [ ] Turing is installable as an optional extension; its absence does not degrade the base self-edit envelope.
- [ ] Neither Turing nor self-edit can implicitly expand authorization.

### Slice 6 — `epic-25-negative-oracles-and-epic-closure` (P0, owner epic #25)

Negative oracles, resume pinning proof, and epic acceptance evidence pass.

**Scope:**
- **Negative oracle 1 — Resume pinning:** Run admitted on Arrangement N, N+1 promoted, then process killed. Resume uses materialized N, not N+1. A previously admitted paused Run resumes with pinned N or explicit authorized migration and original effect identity; never silently substitutes N+1.
- **Negative oracle 2 — Deleted artifact:** Compiled artifact deleted or incompatible → explicit blocked/refusal, not silent latest substitution.
- **Negative oracle 3 — Binding revocation:** Provider Binding revoked after admission → effect rejected, even with valid pinned hash. Immutable execution snapshots are not authorization tickets.
- **Negative oracle 4 — Hostile Arrangement:** Arrangement attempting to add endpoint, credential, tool authorization, evaluation weights, or wire transport → schema/policy refusal.
- **Negative oracle 5 — Routing fallback:** Routing fallback outside declared compatibility and hard-pinned Binding changes refused.
- **Negative oracle 6 — Digest stability:** Identical content + dependencies produce same digest; mutated ancestor/schema/compiler semantics change digest or compatibility.
- **Negative oracle 7 — No duplicate Invocation:** No duplicate canonical Invocation/effect under restart.
- **Epic acceptance evidence:** Execute the epic acceptance checklist on one exact head. Verify all invariants hold: `Goal → Graph → Run → NodeRun → Attempt` remains the only execution spine; foreign harness sessions are provider metadata; `Capability → Provider → Binding → Invocation` is consumed; neither optimizer, foreign harness, nor Turing replaces #804's reconciler.

**Acceptance criteria:**
- [ ] All seven negative oracles have behavioral regression tests that fail on violation and pass on correct behavior.
- [ ] Run admitted on version N resumes with N after N+1 promotion (crash + restart + upgrade test).
- [ ] Deleted/incompatible compiled artifact blocks admission with explicit refusal.
- [ ] Binding revocation after admission rejects effect despite valid pinned hash.
- [ ] Epic acceptance invariants verified with exact-head evidence (commands and results).
- [ ] No second effect architecture, scheduler, reconciler, or promotion path introduced.

## Explicitly out of scope (per epic)

- **#822 Codex App Server provider:** CLOSED and shipped; not a target for further work in this epic's decomposition.
- **#804 persistent Workspace Agent:** M3 owns the ordinary Goal reconciliation. This epic begins from that operational Agent.
- **M9 installable extension bundles (#940/#943):** Arrangements are not Packs. Packs may carry multiple Arrangements alongside Skills/Graph/Persona templates, but no runtime or permission authority is created by a Pack. M9 owns that scope.
- **First-class `ARRANGEMENT` PromotionScope:** Deferred behind an explicit tracked decision per slice 4. The first vertical uses the existing TEMPLATE door.
- **Background Evolution authority (#1867):** Separate from v1.0 tag blocker.
- **Wire-protocol / ProviderAdapter concerns:** Belong to existing `maistro.capabilities.provider_adapters` (#961), not to Arrangements.

## Dependency graph

```
Slice 1 (Arrangement types)  ─────────┐
                                       ├──→ Slice 4 (Promotion pipeline) ──→ Slice 6 (Closure)
Slice 2 (Graph edit vertical) ────────┘                                        ↑
                                                                               │
Slice 3 (Self-edit envelope)  ──→ Slice 5 (Turing extension)  ────────────────┘
```

- Slices 1 and 2 are parallelizable (P0 foundation).
- Slice 3 can proceed in parallel with 1 and 2 (P0 foundation).
- Slice 4 depends on slices 1 and 2 (Arrangement types + Graph edit integration).
- Slice 5 depends on slice 3 (Turing composes over the base envelope).
- Slice 6 depends on all others (closure evidence pass).

## Key references

- [ADR-101: Foreign harness adapters and portability](../adr/ADR-101-foreign-harness-adapters-and-portability.md)
- [ADR-088: maistro-evolve experimental genome optimiser](../adr/ADR-088-maistro-evolve-experimental.md)
- [SPEC-208: Foreign harness adapter](../specs/SPEC-208-foreign-harness-adapter.md)
- [FOREIGN-HARNESS-NODES](../architecture/FOREIGN-HARNESS-NODES.md)
- `packages/maistro-core/src/maistro/graph/harness_targets.py` — epic-level substrate
- `packages/maistro-core/src/maistro/graph/editing.py` — GraphEditor
- `packages/maistro-core/src/maistro/agents/self_edit.py` — self-edit envelope
- `packages/maistro-core/src/maistro/capabilities/providers/codex_app_server.py` — Codex provider
- `packages/maistro-core/src/maistro/governance/promotion.py` — PromotionScope, promotion contract
