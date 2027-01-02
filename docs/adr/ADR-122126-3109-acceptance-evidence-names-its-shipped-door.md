---
id: ADR-122126-3109
title: "Acceptance evidence names its shipped door and its required proof level"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-21
substrate:
  - maistro-engine#ADR-032
  - maistro-engine#ADR-082526-aef8
  - maistro-engine#ADR-082926-25a2
implements: []
related:
  - maistro-engine#SPEC-122126-3109
  - maistro-engine#SPEC-082926-c2d7
  - maistro-engine#ADR-082526-ef55
supersedes: []
superseded-by: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - tests/test_ac_state_contracts.py
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-21
    reason: >-
      extends the acceptance-evidence ladder with a per-criterion contract and
      proof levels (#3109). Recorded for owner review; the normative status of
      the amended ladder changes only when the owner ratifies this decision.
---

# ADR-122126-3109: Acceptance evidence names its shipped door and its required proof level

Implements #3109. Amends the evidence ladder of ADR-032 and the `reachable`
rung of ADR-082526-aef8 without replacing either; the per-change mandate of
#165 stays the enforcement mechanism, extended in place.

## Context

The ladder's top rung, `reachable`, answers one question: is the module the
criterion asserts about in an import graph rooted at real entry points
(ADR-082526-aef8). It cannot answer whether the *test that passed* exercised
the behavior the criterion names, through the composition that ships. A green
isolated test plus an import-reachable module therefore discharges any
criterion in the corpus — including product behavior criteria — and nothing
records what proof a criterion actually requires.

#2703 is the realized defect: #2706/#2707/#2719 merged green, annotated and
import-reachable while the epic's headline path still could not be delivered
(#2754's decomposition records the slices; #2724 the certification gap). Every
rung held. The behavior did not exist. A measurement that cannot distinguish
"the component works in isolation" from "the shipped path works" will keep
producing that outcome, one criterion at a time.

### What the alternatives cost

| Candidate | Why rejected |
|---|---|
| A second acceptance gate beside `check-ac-state.py` | a second criterion identity and a second state authority; #3109 says "the existing canonical schema/gate owns all criterion identity and state" |
| A new front-matter field for per-criterion contracts | the registry schema is `extra = forbid`, so the field is a schema change every consumer inherits; the `ac-state:` markers are body comments for exactly this reason |
| Runtime taint tracking of mock-vs-real composition in tests | a runtime the issue explicitly rules out ("Do not invent a new … runtime"); and it would grade tests, not criteria |

## Decision

A document may attach to any criterion a **contract** — a body block adjacent
to the criterion, `<!-- ac-contract AC-N … -->`, parsed by
`scripts/check_ac_state_impl.py`:

- `kind` — what the criterion is *about*: `component | structural | tooling |
  product | provider`.
- `entry-point` — the shipped door the behavior is observable at:
  `route:METHOD /path` (resolved against `quality/shipped-surface-truth.json`),
  `workflow:FILE` (a real `.github/workflows/` file), `module:DOTTED` /
  `module:DOTTED::SYMBOL` (a module the reachability graph knows), or
  `cli:PATH` (a script in the tree). An entry point that resolves into a test
  tree is refused: a test-only alternate composition is not a shipped door.
- `outcome` — what an observer sees when the door runs; empty is malformed.
- `required` — the proof level the criterion demands: `component |
  integration | shipped | certification`.
- `evidence` / `negatives` — test node ids that prove the outcome and its
  refusal paths. They must carry the criterion's `ac` marker so the measured
  session collects them.

The kind floors the required level: a component or structural criterion may
stop at `component` (it need not run production E2E); `tooling`, `product` and
`provider` criteria floor at `shipped`, and a tool's door is its real workflow.

The gate computes, per criterion with a contract, the highest **proof level**
its measured evidence reaches — `declared`, `component` (measured passing,
isolated), `integration` (evidence additionally scoped `integration|e2e` at a
resolved door), `shipped` (door resolved, evidence bound to it by naming it,
negatives passing). `certification` is never awarded statically: a contract
requiring it reports `certification_unverified` until owner/provider evidence
exists, so unresolved real-provider UAT stays visible instead of becoming a
green rung.

The per-change mandate extends over the same touched set it already owns: a
touched criterion must carry a contract naming entry point, outcome and
required level, and its measured proof must reach that requirement. The
existing `ac-state: unproven AC-N - reason` marker remains the way to declare
a criterion deliberately unproven for a safe partial merge.

**Nothing about legacy measurement moves.** The rungs, tiers, design coverage
and the folded `quality/ac-state-notes/` bound keep their definitions and their
values: a criterion without a contract keeps exactly the rung it measured, and
the extension adds no ratcheted counter. Unchanged historical debt is
inventoried (contract coverage and per-criterion proof in
`quality/ac-state.json`), not retro-enforced. New and newly-claimed criteria
cannot bank weak proof into that population — the mandate refuses them before
they become legacy.

**The binding is necessary, not sufficient.** Requiring the evidence to name
the door it claims to exercise catches wrong-door and test-only compositions
mechanically. It cannot prove the exercise was end-to-end; that is what
`certification` and recorded CI/provider evidence are for, and this ADR does
not claim otherwise.

## Consequences

- A criterion that claims a shipped behavior must be able to say *where* an
  observer would see it. Criteria that cannot say that are not done, whatever
  their markers say.
- `route:` doors resolve against the shipped-surface census, so a contract for
  a route the product does not ship fails closed; the census stays the single
  door authority and no parallel baseline is created.
- Owner review: this ADR is `Proposed`. Until ratified, the mandate's contract
  half is live for touched criteria (which is #3109's own acceptance bar) but
  no document's lifecycle status changes because of it.

## Test plan

`tests/test_ac_state_contracts.py` pins: block parsing and malformed-block
refusal; kind/required floors; door resolution (real census, disabled surface,
test-tree refusal, workflow existence, unknown scheme); the proof ladder
(unmeasured caps at `declared`; skip never discharges; unbound evidence cannot
reach `shipped`; certification reported unverified); mandate grandfathering of
untouched criteria, declared-unproven exemptions, and the relabeled-criterion
and false-complete refusals; and the #2703 pilot door resolving against the
real census without activating deferred functionality.
