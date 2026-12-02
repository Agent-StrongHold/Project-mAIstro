---
inventory-delta:
  packages/maistro-core/tests: +3
  packages/hive-conductor/backend/tests: +14
---

# Design Studio time-travel: inspect and fork a loop at event sequence N (#1615)

The product surface over the #1612 runtime load/fork: a lineage timeline keyed
by the canonical Run's durable event sequence, an inspect-only view at sequence
N (Goal/Rubric revisions, eval-on-Run scores, artifact refs, fence decisions),
and a fork action that creates a child Run with a reason through
`CanonicalDurableRunStore.fork_from_state` — never a client-side snapshot store.

- `packages/maistro-core/tests/graph/durable_runs/test_time_travel.py` (+3):
  the new `state_timeline` observation accessor lists every recorded position
  in order and agrees with `load_state` at each position; it is deterministic
  and writes nothing (continuation version and Run row untouched); an unknown
  Run fails closed instead of answering an empty history.
- `packages/hive-conductor/backend/tests/test_dag_run_time_travel_routes.py`
  (+8, behavioral): the scoped timeline/inspection/fork routes over a real
  `InMemoryRunStore` + `CanonicalDurableRunStore` bridge — inspection projects
  only evidence recorded at or before the epoch; fork creates a QUEUED child
  with the #1612 provenance fact and never writes the source; out-of-range,
  unknown, foreign-Workspace, and non-initiator requests fail closed; a
  bridge-less deployment answers 503, not a fabricated timeline.
- `packages/hive-conductor/backend/tests/test_design_studio_time_travel_contract.py`
  (+6, static source scan): the loop host's time-travel derivations stay pure
  evidence projection; the only fork write is the canonical time-travel route;
  no browser persistence of loop state; fence decisions render as first-class
  timeline rows; the timeline is keyed by the server's event sequences.

The behavioral route tests fail against a tree without the time-travel routes
(the handlers do not exist); the contract scan fails if the page grows a
client-side snapshot store or a second fork path. No claim is made here about
hosted e2e or integration acceptance; those remain separate gates.