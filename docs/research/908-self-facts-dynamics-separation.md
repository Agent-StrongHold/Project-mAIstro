# M8-I slice research note — self-fact decay/contradiction dynamics reuse and store-identity separation

Slice: #2991 (`self-facts-dynamics-separation`, P2). Epic: #908 (M8-I,
persistent Agent self-models), initiative #879. Families under study: **F**
(self-model decay and contradiction handling) and **H** (separating self-model
facts from Persona and Workspace memory). `Part of #908` — this slice does not
close the epic or any sibling slice.

Provenance: experiment run at head `a2d6ae9cb11` (base `ddbfc2c60e4`), in
process, no services, against `packages/maistro-core/src`. The harness is
`packages/maistro-core/tests/memory/learnings/test_m8i_self_facts_dynamics_separation_research.py`
(17 tests, all passing); every number below is its hand-checkable arithmetic.

## The two questions

- **Family F:** are the shipped learnings lifecycle's confidence and decay
  parameters transferable from institutional knowledge to self-facts, or do
  self-facts need their own dynamics? The shipped engine
  (`maistro.memory.learnings.lifecycle`, SPEC-283) ships reinforcement and
  weakening with evidence links (`reinforce` :511, `weaken`), contradiction
  records with unresolved-pair review (`record_contradiction` :566,
  `find_conflicts` :626, `resolve_conflict` :650), hourly decay with a floor
  and an optional retirement threshold (`decay` :841; `decay_per_hour=0.01`
  :451, `decay_floor=0.1` :454, `retire_below=None` :458), supersession
  (:663) and consolidation (:784). Default standing starts at
  `DEFAULT_CONFIDENCE = 0.5` (:1025).
- **Family H:** does a self-model earn its own store identity beside Persona
  / user model / learnings, or should self-facts be a scope/kind inside the
  existing memory substrate (ADR-080 tiers) so ownership stays in one place?

## Dependency state (recorded, not assumed)

The slice plan orders this slice after Slice 1 (`self-write-guardrail-invariants`).
At this head **ADR-070426-9f47 is still `status: Proposed`** (front matter
:6) — the self-write guardrail invariants are not landed. The slice plan
itself scopes this slice to *research and a recorded decision*: it lands no
store, no flag, and no product surface, so no self-model persistence happens
here and the dependency is honored rather than skipped. Any future
persistence-shaped adoption of this decision remains blocked behind 9f47 and
routes through the governance owners, per the epic contract.

## Arm A — decay transfer (family F)

Self-fact-shaped fixtures (agent-attributed `Learning` rows, `category="self-model"`,
`scope=AGENT`) run through `InMemoryLearningLifecycle` with the shipped
institutional parameters, under a deterministic injected clock. Hand-checkable
results (all `±1e-9`):

| step | arithmetic | standing |
|---|---|---|
| observe at T0 | — | 0.500 |
| sweep after 10 h silence | 0.5 − 0.01·10 | 0.400 |
| sweep after 40 h total silence | 0.5 − 0.01·40 = 0.10 → floor | **0.100** |
| re-sweep, same instant | drop 0 — sweeps never double-charge | 0.100 |
| retire arm (`retire_below=0.25`), sweep after 30 h | 0.5 − 0.30 = 0.20 ≤ 0.25 → `retired` | 0.200, row retained with `RETIRED` evidence |
| reinforce at +24 h, sweep, reinforce, sweep +24 h | 0.26 → +0.05 → 0.31; 0.31 − 0.24 = 0.07 → floor | **0.100** |

What this proves about the *engine* (structural transfer):

- the decay shape is linear per silent hour, anchored to each learning's last
  lifecycle touch, floor-held, and never double-charges the same silent hours
  — identical semantics to what institutional knowledge ships with, because
  it *is* the same code path;
- retirement is a status flip with evidence (`confidence decayed to 0.20`
  note, `RETIRED` kind), never a deletion — `list_all` keeps seeing the row,
  and the retired row leaves the decay set and retrieval;
- reinforcement restarts the decay clock from the touch instant.

What it measures about the *parameters* (the family-F leaf question): under
the institutional defaults a self-fact reaches the 0.1 floor after 40 silent
hours (~1.7 days), and **one reinforcement per silent day does not sustain
it** — 0.31 floors out after one further 24 h gap. Institutional knowledge
re-derives itself continuously from org activity; a self-fact persisting
across sessions can go silent for days for reasons unrelated to its truth
(the agent simply did not exercise that capability). The transfer verdict is
therefore split, and this is the slice's answer to "or need their own": the
**engine transfers; the default parameters do not** — and no fork is needed,
because `decay_per_hour`, `decay_floor`, and `retire_below` are constructor
arguments (`InMemoryLearningLifecycle.__init__` :443-470). A self-fact caller
can choose slower decay and a higher floor without a second engine. What a
concrete self-fact parameter set should be is **unmeasured** — no real
self-fact corpus exists at this head (see Record).

## Arm B — contradiction transfer (family F)

Hand-checkable: two contradictory self-facts (0.5 each) → `record_contradiction`
lowers **both** sides by the shipped weaken delta → 0.45 each; one unresolved
`ConflictRecord` for the pair; re-registering the same pair appends fresh
evidence and lowers both again (0.40) without duplicating the record; both
sides stay active and retrievable while unresolved (no winner picked,
ADR-080 part B); a learning cannot contradict itself (`ValueError`);
`resolve_conflict` refuses a blank resolution ("must say what the review
decided"); superseding one side drops the pair out of the default
active-pairs conflict read (`_active_tracked_sides` :616 — a conflict is only
between *active* learnings), while the record and evidence remain auditable.

Transfer verdict: the contradiction dynamics transfer cleanly — unresolved
self-fact pairs surface through `find_relevant`'s `conflicts` field exactly
like institutional-knowledge conflicts, which is the review-queue behavior
family F wants. No self-fact-specific contradiction handling was needed.

## Arm C — revisability transfer (supersession, consolidation)

Superseding a self-fact flips the old row to `superseded` (standing kept —
the ledger preserves the confidence the old statement died with), stores the
replacement at `DEFAULT_CONFIDENCE`, and writes cross-linked `SUPERSEDED`
evidence on both rows; `list_all` still sees both. Consolidating two
self-facts stores one derived row inheriting the strongest source standing
(max(0.55, 0.5) = 0.55), marks the sources `consolidated` (retained, not
erased), and ties a `ConsolidationRecord` to the exact source ids. Transfer
verdict: revisability-with-attribution transfers unchanged.

## Arm D — separation pins (family H, executed)

All four pins pass as executed checks on the shipped stores at this head:

1. **Not a second Persona.** `InMemoryPersonaStore` still refuses a second
   Persona per Workspace (`WorkspacePersonaAlreadyExists`, raised at
   `personas/store.py:59` and `:82`), and a full self-fact dynamics run
   (observe → reinforce → decay) leaves the Workspace's Persona byte-identical
   (`taste`/`style` untouched) — self-facts in the learning substrate have no
   Persona write path at all.
2. **Not user-model facts.** Promoting another user's memory still raises
   `CrossUserPromotionError` and audits exactly one `denied` entry
   (`user_model/promotion.py:94-96`, `_refusal`), and a full self-fact
   dynamics run creates zero user-model facts for any user — the learning
   lifecycle has no path into the user model.
3. **Not org-scoped learnings surfaced in system prompts.** Self-facts are
   agent-attributed (`agent_id` always set; the fixture factory refuses the
   shared-pool shape, `AGENT_EMPTY_WIDENS` is the one axis whose empty value
   widens a read, `persistence/learning_scope.py:12`). Through the shipped
   scope rule: a self-fact is retrievable by its own org+agent only —
   `find_relevant(org_id=ORG_B)` and `find_relevant(org_id="")` both return
   nothing (the org binds exactly, even blank), and another agent's scoped
   read returns nothing. The prompt-surfacing path is agent-attributed too:
   `ContextBuilder.build` reads learnings with the requesting agent's
   identity (`agents/context_builder.py:148` `get_promoted`, `:175`
   `find_relevant`), so a promoted self-fact surfaces only to its own agent's
   context — `get_promoted(agent_id="agent-2")` and cross-org reads return
   nothing.
4. **Write authority inherited, not bypassed.** A self-fact write rides the
   ADR-057 / SPEC-249 gate exactly like any learning
   (`exposure.py:113` `require_write_authority`, the first statement of
   `store.store`): an undeclared mode raises `MemoryUndeclaredModeError`
   before any state changes, and `SYSTEM_MANAGED` denies the agent-actor
   self-write (`MemoryWriteDenied`, fields carrying scope/actor/mode/reason).

## The ownership decision (family H, recorded)

Comparison on the slice's three dimensions, grounded in the pins and arms
above:

| dimension | (a) own store beside Persona / user model / learnings | (b) scope/kind inside the existing learning substrate |
|---|---|---|
| governance fit | must re-wire the exposure gate (`require_write_authority`), the gauntlet, the stage ladder, and centralized promotion — or each omitted one becomes a bypass of ADR-057 / ADR-100126-a9c4 | inherits all four as executed behavior (pin 4; the store gate is the first statement of every mutation) |
| explainability | must re-implement append-only evidence, revision, conflict, and consolidation ledgers to be auditable like its siblings | inherits them by construction (arms A–C: every confidence move names its Run/evaluation or is a declared system kind) |
| storage cost | a second row family plus a second set of durable twins (the in-memory/SQLite/PG pattern learnings ship) for the same record count | one row family in the existing stores; the durable-twin machinery already exists |
| scope rule | needs its own read filter — a **third** compilation of a visibility rule, the exact drift-as-leak shape ADR-013 exists to prevent | the one rule compiled twice serves it unchanged (executed below) |

**Decision: (b) — self-facts as agent-attributed records (a scope/kind:
`category="self-model"`, `scope=AGENT`, `agent_id` always set) inside the
existing learning substrate. No self-model store identity is warranted.** The
deciding evidence is the scope-rule constraint the slice fixes: whichever
shape is chosen must keep scope filtering as the one rule compiled twice, and
only (b) does.

The "one rule compiled twice" is executed, not asserted:
`test_one_scope_rule_serves_self_facts_in_both_spellings` reads the same
self-fact fixture matrix through the Python spelling
(`matches_learning_scope`, `persistence/learning_scope.py:20`) and the SQL
spelling (`learning_scope_predicate`, `persistence/learning_scope.py:57`,
against a real SQLite table) and requires both to agree with each other and
with the expected visibility on every cell — own org+agent, other agent,
cross-org, blank-org (never a wildcard), and a team-bound read matching
nothing. Zero self-fact-specific filter code exists anywhere.

## Negative and WATCH findings (concrete, per the slice contract)

- **Stale-belief risk, with numbers:** under the shipped institutional
  defaults a self-fact floors at 0.1 after 40 silent hours, and one
  reinforcement per silent day does not hold it (0.31 → floor after one
  further 24 h gap). For self-facts, silence is not evidence of falsehood —
  an unexercised-but-true capability claim decays exactly like a
  disproven one. Any adoption must choose self-fact-specific
  `decay_per_hour`/`decay_floor`/`retire_below` (constructor-configurable)
  and treat the institutional defaults as wrong-by-default for this shape.
- **Surfacing risk, concrete:** the agent-attribution pin holds only where
  the caller passes an agent identity. A context-assembly call that leaves
  `agent_id=""` (the `ContextBuilder.build` default) performs an org-wide
  read that includes every agent-attributed row in the org — other agents'
  self-facts would enter that prompt context. Under shape (b) the separation
  depends on call-site discipline (always assemble with an agent identity),
  not on the store. A store-owned guarantee is exactly what shape (a) would
  have bought, and the price (a third scope-rule compilation plus a second
  governance wiring) is what shape (b) refuses to pay. Any persistence
  adoption must either enforce agent attribution at the assembly boundary or
  revisit this trade-off with the memory owners.
- **Unresolved-pair risk:** contradictory self-facts stay active and
  retrievable while unresolved (by design, ADR-080 part B); a self-model that
  retrieves both sides into context must surface the conflict rather than
  silently pick a side — `find_relevant` returns the pair's
  `SurfacedConflict` for exactly this, but no caller behavior for self-facts
  is shipped or measured here.

## Disposition

**WATCH.** The dynamics engine transfers structurally (no second engine is
proposed — the transfer did not measurably fail; the parameters are
constructor-configurable), and the ownership decision is recorded with
executed evidence for shape (b). What keeps this leaf at WATCH rather than
INCUBATE: no real self-fact corpus exists at this head, so parameter adequacy
for real agent self-facts is unmeasured; ADR-070426-9f47's guardrail
invariants are still Proposed and gate any self-model persistence; and the
blank-agent surfacing risk needs an owner decision before any production
shape. Promotion conditions, concrete: (1) 9f47 lands its guardrail checks;
(2) a real-corpus experiment measures self-fact decay/contradiction parameter
adequacy against this note's fixtures as the machinery baseline; (3) the
surfacing call sites that assemble context without an agent identity are
enumerated and either fixed or explicitly accepted by the memory owners.

## Record

This note reports a machinery experiment, not a real-agent one. The fixtures
are self-fact-*shaped* records over shipped classes; the confidence and decay
numbers are the shipped engine's actual, re-runnable behavior on those
fixtures (`packages/maistro-core/tests/memory/learnings/
test_m8i_self_facts_dynamics_separation_research.py`, 17 tests), not
measurements of any real agent's self-model, and must never be quoted as
such (the M8-E/M8-C4 honesty rule). No product code, flag, store, or
authority path changed in this slice; the ownership decision is a recorded
research disposition, not a shipped contract.
