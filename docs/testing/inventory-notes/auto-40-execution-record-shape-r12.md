---
inventory-delta:
  packages/maistro-core/tests: +56
---
# auto-40-execution-record-shape-r12

One new file,
`packages/maistro-core/tests/graph/test_template_runtime_record_shape.py`
(56 node IDs). Purely additive; no existing test was changed or removed. The
delta covers the whole file, including the two pytest-in-subprocess cases —
each subprocess invocation re-runs a subset of this same file, which is
already counted, so no second delta is owed for them.

**The issue.** #40's residue: the name-based R12 exclusion refused execution
identity and honestly refused the rest — `status`, `ordinal`, `started_at`,
`finished_at`, `deadline_at`, `expires_at`, `issued_at`, `holder` are ordinary
words in legitimate definition data — so an execution record projected under
an innocent parent key (`metadata={"execution": {"status": "failed",
"ordinal": 3, "deadline_at": …}}`) was accepted, stored and read back by every
store family. ADR-120226-b0d9 closes it structurally: a dict carrying a
canonical execution status beside an execution-evidence sibling is refused as
one unit, at construction, at every store `put` (`revalidated()`), and at
durable reconstruction.

**What the suite proves.**

- *The refusal.* Record shapes under every open template field, inside lists,
  at depth, in a `GraphTemplate`'s embedded Nodes — each reported at the
  record's own path, once, not key-by-key. Plus the part that makes it real:
  the actual `model_dump()` of `Run`, `NodeRun`, `Attempt`, `AttemptResult`
  and `ExecutionLease` is refused, so the rule recognises the records it was
  derived from, not just hand-written dicts.
- *The legitimate shapes.* `expected_response.status=200`, an output schema's
  `status` property, a schedule's own `deadline_at`, a lone canonical status,
  a lone `ordinal`, `created_at`/`updated_at` companions — every documented
  definition shape still constructs and instantiates, because one key alone
  is never evidence.
- *The split.* `separate_runtime_state` moves a record whole: nothing of it
  survives under its own keys in the definition half (the harmless-key
  persistence AC-9 forbids), the runtime half comes back to the caller, and
  the projection's output actually constructs.
- *The model pin.* `EXECUTION_STATUS_VALUES` equals the `RunStatus` ∪
  `AttemptStatus` value set in both directions, and the evidence keys are
  exactly `RUNTIME_STATE_UNENFORCEABLE` minus `status` — no invented names,
  no drift without a failing test. The production module still does not
  import `maistro.runs`; the pin runs toward it.
- *Persistence, on all three store families.* A template valid at
  construction is refused at `put` once mutated in place (the boundary
  `validate_assignment` cannot see), a refused put persists nothing, and a
  mutated `GraphTemplate` through an embedded Node is refused too. The
  PostgreSQL leg runs under `MAISTRO_TEST_PG_DSN` rather than skipping
  (#135): reconstruction is one of the three enforcement boundaries.
- *Byte-equivalence across stores.* The same legitimate content put into
  memory, SQLite and PostgreSQL reconstructs with equal `content_hash` and
  equal canonical bytes (the sorted-key form the hash is defined over —
  JSONB normalises key order, so an insertion-order dump is not a stable
  byte form across backends). That is AC-12 with the record rule active.
- *Instantiation identity.* Fresh identities per call, never derived from
  template fields; provenance pins the exact version and hash and does not
  move between calls.
- *The negative mutation.* In-process, disabling
  `_execution_record_shape` admits the audit record — so the refusal is
  caused by the structural check, not by a name hit. In a subprocess, a
  plugin with the same one-line mutation makes the refusal suite fail, and
  the same selection passes without the plugin: the suite genuinely depends
  on the check being active.

**Failing-before, at the exact base SHA** (`091f4604`): the base module
admits the audit record verbatim, and this file cannot even collect there
(the structural contract does not exist). Green-after on this branch with
memory, SQLite and PostgreSQL legs.
