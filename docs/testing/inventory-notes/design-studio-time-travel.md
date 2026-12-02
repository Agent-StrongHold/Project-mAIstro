---
inventory-delta:
  packages/hive-conductor/backend/tests: +26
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
  (+19, behavioral): the scoped timeline/inspection/fork routes over a real
  `InMemoryRunStore` + `CanonicalDurableRunStore` bridge — inspection projects
  only evidence recorded at or before the epoch; fork creates a QUEUED child
  with the #1612 provenance fact and never writes the source; out-of-range,
  unknown, foreign-Workspace, and non-initiator requests fail closed; a
  bridge-less deployment answers 503, not a fabricated timeline; and a
  projection row's `canonical_run_id` is attributed before the durable spine
  is read or written on ANY surface — the scoped reader must admit the caller
  to the Run and the Run must be filed in the row's own Workspace (the
  read-side twin of the fork's mutation-gate check, the invariant
  routes/eval_judge.py states; with neither a reader nor a Run store, reads
  refuse rather than serve an unattributed timeline). The proof-run test runs
  the real #795/#989 `run_design_loop_proof` scenario unchanged and opens its
  Run through the product routes: both fence decisions are timeline rows, the
  launch position is inspectable with its Goal binding, the planted Rubric-v1
  failure and the passing v2 re-evaluation are eval-on-Run score rows, and a
  fork at sequence 1 yields a queued child. A sibling runs all three surfaces
  over the canonical fallback detail with NO projection row at all — the
  production path for #795/#989 proof Runs, which mint no dag-run row.
  Seven degenerate-path tests complete the matrix: every surface answers the
  spine-unavailable 503 while no engine is started (the projection row stays
  readable — the refusal is the bridge, not the read boundary); a Goal-bound
  Run (#1572 immutable admission fields) has its binding relayed verbatim by
  the inspection without re-deriving a second authority; a degraded bridge
  (Run store wired, no scoped reader) still admits the fork over the embedded
  Workspace authority; authority loss at the fork's mutation gate is the 503,
  not the seam's 404 (#2466), with no child admitted; an engine with the
  durable Graph store but neither a scoped reader nor a canonical Run store
  refuses the lifecycle mutation with the 503 and answers reads with the
  unattributable 404, never an unattributed timeline; a projection row filed
  in a foreign Workspace cannot delegate the fork or either GET even for the
  Run's own initiator; and the projection helpers fail closed on malformed
  durable records (never a partially invented fence decision, fork fact, or
  artifact ref). Two further fail-closed reads pin the attribution edge
  cases: an authority layer that ERRORS while resolving the canonical Run
  (reader or embedded store) refuses the read like a foreign or absent one,
  and an inspection with no Run store on the bridge still answers the
  durable state with honestly empty eval evidence.
- `packages/hive-conductor/backend/tests/test_design_studio_time_travel_contract.py`
  (+7, static source scan): the loop host's time-travel derivations stay pure
  evidence projection; the only fork write is the canonical time-travel route;
  no browser persistence of loop state; fence decisions render as first-class
  timeline rows; the timeline is keyed by the server's event sequences; and a
  superseded inspection answer is discarded — `stepTo` (an event-handler flow
  with no effect cleanup) records the requested sequence in a ref and checks
  it ahead of every settlement (ready, malformed, failed). The scan carries
  its own negative control: with the two guard statements stripped it must
  count three unguarded settlements, so it is a detector, not a tautology
  (shown flagging all three against the pre-guard page source).

- `packages/hive-conductor/tests/e2e/design-studio-time-travel.spec.ts`
  (Playwright, outside the pytest suite inventory): the shipped page and its
  loop host bundled into an ephemeral browser page (the suite's
  rich-tooltip harness pattern, no backend needed) and driven against the
  exact response shapes the routes suite pins — the parse layer and the
  stepTo/fork wiring execute for real; the timeline's epochs and the
  first-class fence row render from the durable answer; inspect-at-N shows
  the disclosed Goal binding, score row, and artifact ref; a fork without a
  non-blank reason is refused before any call; the fork POST carries the
  reason; and the child affordance re-points the host at the forked child
  (the in-page loop state resets when `?run=` names a different Run). Malformed
  timeline and inspection answers fail closed. A superseded slow inspection
  cannot overwrite a newer selection: sequence 1's answer is held until
  sequence 2's is on screen, then released — the header, state hash, score
  row, `aria-current` row and fork target all still name sequence 2 (with the
  guard stripped this fails, showing sequence 1's state labelled "sequence 2").
  No loop state is persisted in browser storage. This complements, and makes
  no claim about, the hosted `hive-conductor-e2e-ui` run.

  Fence-row anchoring (repair round, 2026-12-02): a timed fence decision is
  placed after the LAST epoch recorded at or before its `answered_at` — the
  state the decision was answered against — not after the first epoch that
  postdates the answer. The spec's 12:05 answer between the 12:00 and 12:10
  epochs asserts `answered against seq 1`, and fails against the pre-fix
  placement (shown: HEAD's `deriveTimeTravelRows` anchored the same fixture
  at sequence 2, contradicting the module's own docstring). The timeline read
  is keyed off every install of the Run evidence — including the fresh
  evidence the fence accept handler installs after the decision is persisted,
  so the new fence row becomes visible without remounting; the fence-accept
  flow itself is exercised by `design-studio-loop-host.spec.ts` against a
  live backend, not by this harness, so that dependency edge is asserted
  only through the acceptance flow there (residual, noted for review).

The behavioral route tests fail against a tree without the time-travel routes
(the handlers do not exist); the cross-linked-row GET refusal and the child
affordance test fail against a tree without the attribution check / the
`?run=`-param reset (both were shown failing before their fixes landed). The
contract scan fails if the page grows a client-side snapshot store or a
second fork path, and the supersession scan fails against the pre-guard
`stepTo` (three unguarded settlements); the browser spec's supersession test
fails against the page with the guard stripped (the panel then shows
sequence 1's state hash, event count, and score under the header "Inspect at
sequence 2"). No claim is made here about
hosted e2e or integration acceptance; those remain separate gates.

Reconciliation note: the inspection seam's canonical `goal_context_of` reader
fails closed on a non-string Goal revision, and the #795 proof records its
revision as an int. The time-travel inspection therefore relays the same
canonical provenance keys verbatim when the seam discloses no binding
(stringifying the recorded revision for display); an unrecorded revision stays
absent. This is a read projection of durable facts, not a second Goal authority.
