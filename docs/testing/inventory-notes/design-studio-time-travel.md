---
inventory-delta:
  packages/hive-conductor/backend/tests: +22
  packages/maistro-core/tests: +3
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
  (+15, behavioral): the scoped timeline/inspection/fork routes over a real
  `InMemoryRunStore` + `CanonicalDurableRunStore` bridge — inspection projects
  only evidence recorded at or before the epoch; fork creates a QUEUED child
  with the #1612 provenance fact and never writes the source; out-of-range,
  unknown, foreign-Workspace, and non-initiator requests fail closed; a
  bridge-less deployment answers 503, not a fabricated timeline. The ninth
  test runs the real #795/#989 `run_design_loop_proof` scenario unchanged and
  opens its Run through the product routes: both fence decisions are timeline
  rows, the launch position is inspectable with its Goal binding, the planted
  Rubric-v1 failure and the passing v2 re-evaluation are eval-on-Run score
  rows, and a fork at sequence 1 yields a queued child.
  Six degenerate-path tests complete the matrix: every surface answers the
  spine-unavailable 503 while no engine is started (the projection row stays
  readable — the refusal is the bridge, not the read boundary); a Goal-bound
  Run (#1572 immutable admission fields) has its binding relayed verbatim by
  the inspection without re-deriving a second authority; a degraded bridge
  (Run store wired, no scoped reader) still admits the fork over the embedded
  Workspace authority; authority loss at the fork's mutation gate is the 503,
  not the seam's 404 (#2466), with no child admitted; an engine with the
  durable Graph store but no canonical Run store refuses the lifecycle
  mutation while reads keep answering; a projection row filed in a foreign
  Workspace cannot delegate the fork even for the Run's own initiator; and the
  projection helpers fail closed on malformed durable records (never a
  partially invented fence decision, fork fact, or artifact ref).
- `packages/hive-conductor/backend/tests/test_design_studio_time_travel_contract.py`
  (+6, static source scan): the loop host's time-travel derivations stay pure
  evidence projection; the only fork write is the canonical time-travel route;
  no browser persistence of loop state; fence decisions render as first-class
  timeline rows; the timeline is keyed by the server's event sequences.

The behavioral route tests fail against a tree without the time-travel routes
(the handlers do not exist); the contract scan fails if the page grows a
client-side snapshot store or a second fork path. No claim is made here about
hosted e2e or integration acceptance; those remain separate gates.

Reconciliation note: the inspection seam's canonical `goal_context_of` reader
fails closed on a non-string Goal revision, and the #795 proof records its
revision as an int. The time-travel inspection therefore relays the same
canonical provenance keys verbatim when the seam discloses no binding
(stringifying the recorded revision for display); an unrecorded revision stays
absent. This is a read projection of durable facts, not a second Goal authority.
