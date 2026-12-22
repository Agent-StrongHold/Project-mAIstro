# Collaboration primitives — evidence and adopter's notes (2026-12-22)

Scope: design input for **W8 (#3243)** and the §12.2 contribution contract (W4 #3234). Status: **Provisional (§0.4)** pending the W0 spikes named in spec §13.3. This note records what was read, what is adopted, what is rejected, and why — in the shape of the 2026-12-21 ownership review.

Source: `earendil-works/pi` monorepo at `dfe4849e` (2026-12-22): `apps/roam/README.md`, `apps/roam/docs/{sessions,things,target-api}.md`, `apps/p2/docs/rooms-v3-model.md`, `packages/{chord,durable,telemetry}/README.md`. Seven published packages; `apps/roam` and `apps/p2` are applications on top of them.

## 0. Framing

Pi Roam is "one Pi per person": a per-user server with one isolated worker per session, whose cross-user capability model is **ticks computed per answer** and whose shared-state model is **a deterministic fold over a server-sequenced journal**. Two facts bound what we take from it:

1. `apps/p2` is labelled *"a prototype. It will be gone soon … Do not build on it."* The primitives are the asset; the code is not a dependency.
2. Its trust boundary is **the OS user** (filesystem permissions on a private data directory). That is correct for a laptop and wrong for "thousands of users on dozens of pods." Our boundary stays canonical identity (`maistro.users`, #3196).

So: adopt three *shapes*, reject the *deployment model*, and record the mapping to what already exists in the spec.

## 1. What was read, package by package

| Package | What it is | Disposition |
|---|---|---|
| `pi-agent-core` | Agent runtime, tool calling, state | Nothing to adopt. |
| `pi-ai` | Unified multi-provider LLM API | We have richer routing in `maistro/decisions/`. Skip. |
| `pi-tui` | Terminal UI | N/A. |
| `pi-telemetry` | Vendor-neutral telemetry contracts **with a conformance test suite as a first-class artifact** | **Adopt the pattern.** Our `test_episodic_store_conformance.py` is the instinct applied to one store; the shape is "contract package + conformance suite a third party can run." Candidate for the §12.4 operation contracts (W2). |
| `pi-durable` | Durable conversation / task / document runtime; **handoff** = a session's agent passing a bounded task to a fresh agent with a projection of context | **Adopt the vocabulary.** "Handoff" is the cleanest statement of §10.3 delegation we have seen: bounded, projection-based, the receiving agent does not inherit the sender's authority. |
| `chord` | Object runtime across processes: contracts, store, links, plugins with hot reload, workers | **Adopt the plugin contract shape** (§3 below). |
| `apps/roam` | Server + session workers + things layer + ticks | **Adopt the primitives** (§2). Reject single-owner trust. |
| `apps/p2` | Durable UI prototype; Rooms v3 | **Adopt Rooms v3 as the shared-state model** (§2.2). Explicitly not a dependency. |

## 2. Adopted primitives → spec §13.3

### 2.1 Ticks — "the answer is computed, never read from a role" → §13.3.1

**What Pi Roam does** (`docs/things.md`): one *answer* per `(caller, thing, workspace)`, computed from role rows, the thing's place in the tree and the kind's rung table. The answer is a set of ticks, each naming the methods it gives. Plugin code reads ticks only from an answer or an admission, never from a role. `callerKey` is filled by trusted admission, never from input (`docs/sessions.md`).

**Why it matters here.** The §10.2 authority matrix is currently prose: "the agent MUST NOT independently settle lifecycle state." Prose is enforced by checks, and checks can be omitted — which is the CUT-05 finding in its original form. Ticks make the matrix *structural*: an agent actor has no `settle` tick because no rung grants it one, so the forbidden method is unreachable rather than guarded.

**Adopter's notes.**
- (a) Delegation (§10.3) must be **tick narrowing** — a delegated actor's ticks are a subset of the delegating principal's. Any path that could widen is a defect.
- (b) The **attention budget (#3300) is a tick** on the user's attention thing. *Never disturb* = no `interrupt` tick. This is why AC-64 ("the model cannot override") is a theorem and not a guard.
- (c) Ticks belong in the **typed operation contract** (§12.4): an operation names its required tick, so transport adapter and capability invocation runtime check one thing.
- (d) Open for the W0 spike: whether the existing goal / proposal / run services can be expressed as rung tables over one vocabulary **without a second authorization path**. If a service needs its own checks, the shape is wrong for that service and the spike should say so.

**Rejected from the source:** role *inheritance* through a place below the thing (`ticksThrough`). Our tree is shallower (workspace → project) and v1 is single-member; inheritance is a W8 question, not a W0 one.

### 2.2 Sequenced inputs — "the server orders and never runs the sketch's code" → §13.3.2

**What Rooms v3 does** (`apps/p2/docs/rooms-v3-model.md`): one sequence per room; inputs stamped `{seq, from, at}`; every view folds the same deterministic `apply`; checkpoints let joiners start late and the server trim; exactly-once via per-editor counters; cursors and presence bypass the sequence; the agent is `from: "agent"`, an ordinary input source with `read`/`input`/`update`/`merge` verbs; model-version bump = new epoch.

**Why it matters here.** §13 says shared projects are post-v1 and "nothing in v1 may preclude them." The naive v2 design is CRDTs or leader election across pods. Rooms v3 is the third option, and it is **already what §10.7 describes**: "event-driven durable reconciler … lease ownership with fencing tokens … deduplication of wake events and commands … dozens of pods MUST NEVER produce duplicate decisions." A project's state is a fold; the agent is an input source. We would be *naming* the reconciler's projection as the collaboration substrate, not adding a layer.

**Adopter's notes.**
- (a) Goal transitions, graph proposals and attention escalations are **inputs**, and inherit ordering, dedup, replay and crash recovery for free. None should grow a private eventing path.
- (b) Determinism is the `apply` contract: arguments and `meta` only. A fold that reads the clock or the network is a defect — this is the §10.5 atomicity rule restated for state.
- (c) Checkpoints are the reconciler's projection snapshots. The agent reads through the same read barrier a view does (checkpoint + raw inputs since, labelled `seq`/`head`) — no privileged read.
- (d) Epoch = §11.4 rollback for the collaboration layer. An old-epoch input is refused, not reinterpreted.
- (e) Peer state (presence, cursors, selection) is **never** project truth. This is the line that keeps §4.4 (derived artifacts carry owner + scope) clean: presence has no scope to carry because it is not stored.

**Open for the W0 spike:** prove two pods under §10.7 leases produce the same fold for one journal (this is AC-02 restated with a concrete artifact).

### 2.3 Contribution facets → §13.3.3

**What Pi Roam / Chord do:** a plugin is four facets — `contract`, `server`, `worker`, `web` — each a versioned surface against `/v1/<facet>`, so a plugin *outside* the repo type-checks against an installed host and runs its tests against it (`testPlugin`, `testServer`, `openPage`). Facets hot-reload independently; a `contract` edit is a reload, a base edit is "restart needed" and named as such.

**Why it matters here.** §12.2 lists nine things a contribution declares. It does not say in what *shape*, and "shape" is the difference between a contract that can be checked and one that can only be documented. Facets give the W4 Workshop contribution contract a compile target.

**Adopter's notes.**
- (a) A facet that **submits** must name its tick; a facet that **renders** must ask the answer and never assume a tick. That single rule is what makes AC-22 ("the agent and the UI share authorized capabilities") checkable.
- (b) Version each facet against the host independently. A `contract` bump is a new epoch (§13.3.2), never a reinterpretation — same rule, different layer.
- (c) The repo already has the right ADRs (`ADR-121326-2861` workshop core protocols; `ADR-120326-b51e`); facets are their packaging, not a replacement.

## 3. Rejected

| From the source | Why not |
|---|---|
| Single-owner server; filesystem permissions as the trust boundary | Wrong for multi-tenant. Canonical identity is the boundary (#3196). |
| Role inheritance through the tree (`ticksThrough`) | v1 is single-member; W8 question. |
| `apps/p2` as code | The authors say so. |
| Pi's "no built-in permission system" stance | We need §10.2 to be structural, not optional. |
| Device-policy config layering (`/etc/pi`, registry keys) | Deployment concern; Workshop composition runtime (§12.1) owns this differently. |

## 4. Mapping to existing traceability

| Spec | Already says | §13.3 adds |
|---|---|---|
| §3.1 rule (e) | every interaction carries an authenticated principal | `caller` is admission-filled; ticks are computed *from* that principal |
| §10.2 | agent submits, never settles | a rung table makes `settle` unreachable for an agent actor |
| §10.3 | delegation narrows authority | delegation = tick narrowing (the same statement, one vocabulary) |
| §10.5 / §10.7 | atomic decision→execution; durable reconciler with leases | the project fold *is* the reconciler's projection; inputs are the commands |
| §11.4 | graph rollback semantics | epoch bump = rollback for collaboration state |
| §12.2 | contribution declares 9 things | four facets as the declaration shape |
| §12.4 | transport obligations: replay, cursor, ordering, backpressure | inputs + per-editor counters + checkpoints are those obligations made concrete |
| #3300 (attention) | never-disturb is a hard gate | `interrupt` is a tick; the gate is the absence of a tick |

## 5. Spikes (W0 unless noted; each → a verdict, not an implementation)

- **S-1 Ticks.** Express goal / proposal / run authority as rung tables over one tick vocabulary. Verdict: is there any service that needs a second authorization path?
- **S-2 Fold.** Express `Goal` + `GraphProposal` as `apply` over one journal; prove same-fold on two leased pods (AC-02). Verdict: does any state need a CRDT or a leader?
- **S-3 Facets (W4).** One existing widget as four facets, type-checked from outside the repo. Verdict: does the shape fit the existing Workshop core protocols ADRs without amendment?

## 6. Closure

| Item | Status |
|---|---|
| Source read; primitives vs deployment model separated | Done (this note) |
| Spec amended with the three primitives as Provisional design input | Done — §13.3, design notes at §10.2 and §12.2 |
| ADRs (ticks, sequenced inputs, facets) | Proposed — land with the W0 spikes |
| Spikes S-1..S-3 | Open — W0 #3229 / W4 #3234 |
| OR-B (team-owned vs project-owned agent) | Unchanged — still pending owner confirmation (§0.4) |

Refs: #3243 (W8), #3234 (W4), #3229 (W0), #3220 (epic), #3300 (attention budget), #3230 (ACs).
