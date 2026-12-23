---
id: ADR-120226-b0d9
title: "An execution record is refused by shape, not by name: closing SPEC R12's residue"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-02
accepted: 2026-12-21
history:
  - status: Proposed
    date: 2026-12-02
  - status: Accepted
    date: 2026-12-21
    reason: "Accepted by the project owner on 2026-12-21: the Persistent Agent specification (docs/architecture/persistent-agent.md, PR #3196) applies this work against this ADR; the owner ratified every ADR that specification binds to."
substrate:
  - maistro-engine#ADR-081226-bb3a
implements:
  - maistro-engine#SPEC-081226-bb3a
related:
  - maistro-engine#ADR-082926-d0dc
  - maistro-engine#ADR-082926-65bf
supersedes: []
superseded-by: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/graph/test_template_runtime_exclusion.py
  - packages/maistro-core/tests/graph/test_template_runtime_record_shape.py
layer: Foundation
owners:
  - '@BlakeMatthews-dev'
---

# ADR-120226-b0d9: An execution record is refused by shape, not by name

## Context

SPEC-081226-bb3a **R12** forbids live execution state — Run/NodeRun/Attempt
identifiers, terminal state, retry counters, runtime
cancellation/deadline state — from persisted `NodeTemplate`/`GraphTemplate`
content. The name-based exclusion (`RUNTIME_STATE_FIELDS`) enforced the
identity half, and correctly refused to enforce the rest: R12's remaining
vocabulary (`status`, `ordinal`, `started_at`, `finished_at`, `deadline_at`,
`expires_at`, `issued_at`, `holder`) is ordinary words that legitimately
appear in definition data, and template content is revalidated when a durable
store reconstructs it — a name-level ban would stop previously-valid persisted
templates from loading and take their schedules with them.

That residue was explicitly raised rather than guessed away
(`RUNTIME_STATE_UNENFORCEABLE`, issue #40): closing it "needs structural
detection or a reserved namespace, not a longer list". The audit that
motivated this decision was one line:

```python
NodeTemplate(
    ...,
    metadata={
        "execution": {"status": "failed", "ordinal": 3, "deadline_at": "2026-10-23T00:00:00Z"}
    },
)
```

— accepted, stored, and read back by every store family, because no key in it
is name-rejected. Two of the two proposed mechanisms were weighed:

- **A reserved runtime namespace** (refuse or quarantine everything under a
  reserved key such as `runtime`/`execution`) fails on the same vocabulary
  problem it is meant to solve: nothing stops an execution record arriving
  under `last_run`, `state`, `projection` or any user-chosen parent key, and a
  namespace that claims to be the only carrier of runtime state is a promise
  the dict shape does not keep. It also taxes honest authors, who would have
  to learn which parent keys are reserved.
- **A record-shape structural validator** recognises the record itself,
  wherever it hides, by what it carries rather than by what it is called
  under.

## Decision

A dict is an **execution record** — refused as template content at every
boundary — when it carries **a canonical execution status value beside at
least one sibling execution-evidence key**:

- the status vocabulary is exactly the value set of `RunStatus` and
  `AttemptStatus` (`EXECUTION_STATUS_VALUES`; pinned to those enums by test,
  the same discipline `RUNTIME_STATE_FIELDS` is pinned by);
- the evidence keys are exactly `RUNTIME_STATE_UNENFORCEABLE` minus `status`
  itself (`EXECUTION_RECORD_EVIDENCE_FIELDS`): `ordinal`, `started_at`,
  `finished_at`, `deadline_at`, `expires_at`, `issued_at`, `holder`.

One key alone is never enough — that is the property that keeps every
documented legitimate shape valid:

| content | verdict | why |
|---|---|---|
| `{"expected_response": {"status": 200}}` | valid | `200` is not an execution status value |
| output schema `{"status": {"type": "string"}}` | valid | value is a schema, not a status string |
| `{"deadline_at": "..."}` on a schedule | valid | no canonical status beside it |
| `{"status": "failed"}` (a document status) | valid | no execution evidence beside it |
| `{"status": "failed", "ordinal": 3, "deadline_at": …}` | **refused** | terminal status + retry counter + deadline state |

The refusal is per-record, not per-key: a record-shaped dict is reported at
its own path and removed **whole** by `separate_runtime_state`, because
splitting a record key-by-key would reassemble its status beside its
timestamps under the harmless keys it arrived with — the exact persistence
AC-9 forbids. The runtime half is returned to the caller (R13) rather than
dropped.

**Enforcement points are the boundaries content crosses, not call sites:**
the model validators (construction), every store `put` via `revalidated()`
(mutation just before persistence — `validate_assignment` cannot see in-place
mutation of open dicts), and durable reconstruction (pydantic re-runs
validators on `model_validate_json`). Save/instantiation adapters
(`from_node`, `from_graph`, `snapshot_to_template`, recipe/AgentIdentity
importers) construct through the same models and inherit the rule without
learning about it.

### Compatibility disposition (repeatable, by construction)

No payload format or schema changes: templates persist as JSON exactly as
before, so there is no migration step to repeat. The disposition is defined
by the predicate itself, which is a pure function of content:

- **Historical legitimate versions reconstruct byte-identically.** Definition
  data that never formed a record (the table above, and every template the
  name-based rule accepted without identity keys) passes the new rule
  unchanged; provenance, hashes and exact-version reconstruction across
  memory/SQLite/PostgreSQL are pinned by test.
- **A stored row carrying an execution record refuses loudly at the boundary
  that reads it.** Such a row could only exist by smuggling around the
  pre-existing name-based boundary; R12 declares its content invalid, and
  silently re-serving a replayable execution record — the failure this
  decision exists to close — is worse than the read error. The refusal is the
  same `RuntimeStateInTemplate` with the record's path, at write and at
  reconstruction alike.

### Known residue, stated rather than narrowed

Structural detection is complete over *record-shaped* state, and honestly
incomplete over fragments: a projection that strips a record down to
`{"holder": "w", "expires_at": "…"}` (a lease minus every identifying or
epoching key) is indistinguishable from a licence holder with an expiry and
stays valid. Every *whole* canonical record — `Run`, `NodeRun`, `Attempt`,
`AttemptResult`, `ExecutionLease` dumps — is refused, because each carries
name-rejected identity keys or the status-plus-evidence cluster. This ADR
records that boundary; a stricter rule needs caller context, not a longer
word list, and remains raisable without reopening this decision.

## Consequences

### Positive

- R12's full vocabulary — terminal state, retry counters, started/finished
  times, deadlines — is enforced at construction, persist and reconstruct,
  for both template families and for the Nodes a `GraphTemplate` embeds.
- The documented legitimate shapes (HTTP status, output schemas, schedules)
  keep working, including on historical rows.
- `separate_runtime_state` and the adapters now split records wholesale, so
  an execution→template projection cannot persist runtime state under the
  keys it arrived with.

### Negative / Trade-offs

- A definition that legitimately stores a canonical status string beside
  `ordinal`/`started_at`-shaped siblings (rare, and already a description of
  execution-shaped state) must now be phrased differently — the refusal names
  the path and points at `separate_runtime_state`.
- The status vocabulary is a literal set in a module that must not import
  `maistro.runs`; it is pinned to the enums by test instead of by import, so
  an enum edit fails the suite until someone decides.

### Neutral

- `RUNTIME_STATE_UNENFORCEABLE` keeps its name and its reasons: each entry is
  simultaneously an evidence key of the record detector and the reason that
  key alone is never refused by name.
