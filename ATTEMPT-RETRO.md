# ATTEMPT-RETRO — lane L2826, issue #2826 (pack-driven lanes), repair round

## What I tried
- Read job context (`dispatch-context.json`, prior check-4.log, prior result.json): the real recorded
  gate failure was suite-inventory drift (+13); retros unanimously flagged `NotImplementedError`,
  sandbox-cleanup wiring, and stubbed reclaim as the substantive gaps.
- Rewrote `packages/maistro-core/src/maistro/factory/pack_lanes.py` (~520→~700 lines):
  - Real execution loop `_execute_with_budget_and_permissions`: per graph node — quota gate →
    budget-ceiling check → one canonical Attempt via a new `PackLaneAttemptRunner` seam
    (deployment wires `RunExecutionService.execute_node`; lane never fabricates Attempts) →
    usage extraction into the ledger.
  - Fixed `_create_child_run`: the old code built a `Run` model directly (violating
    `actor_principal_id` and goal-pairing validators) and passed it to `create_run`, whose
    protocol takes a **Graph**. Now calls `run_store.create_run(graph, parent_run_id=…,
    actor_principal_id=…, goal_id=…, goal_revision=…, persona_id=…)`; pack graph asset
    instantiates as the child Run's Graph via `instantiate_graph_asset().instantiate()`.
  - Lifecycle via `transition_path` (created→queued→running→terminal), not invented jumps.
  - Fixed `_cleanup_sandbox`: backend handle from `_spawn_sandbox` is now stored and used.
  - Fixed `stop()`: called nonexistent `run_store.cancel_run`; now canonical transitions.
  - Implemented `_reclaim_inflight_attempts` via `list_node_runs`/`list_attempts`/
    `reclaim_expired_attempt` (lapsed leases → CANCELLED+RECOVERED; live leases resume).
  - `PackLaneSpec` gains `actor_principal_id` + `goal_revision`; `__post_init__` refactored to
    the module's loop pattern (radon C(11) → below ratchet).
- Tests `test_pack_lanes.py`: 13 → 42 (admission, budget ceiling, quota stop, permission gate,
  sandbox teardown, reclaim, default usage extractor, one end-to-end run against the real
  `InMemoryRunStore` with a real parent Run — probe-validated first).
- Ledgers: vulture `--update` banked 3 new identities; reachability baseline gained
  `maistro.factory.pack_lanes` (+ `_notes` rationale); inventory note
  `docs/testing/inventory-notes/auto-2826-2826-pack-driven-lanes-a-child-run-d821.md` (+42).

## What worked
- `uv run pytest packages/maistro-core/tests/factory …test_pack_contracts.py` → 227 passed.
- `uv run mypy` (canonical 7-package command) → Success, 1036 files.
- `uv run ruff check .` / `ruff format --check .` → clean; suite inventory → ok (+42 recorded);
  radon → 124=124; reachability → exit 0; real-store probe: STATE completed, 2 NodeRuns, child
  Run COMPLETED, budget 200 tokens.

## What didn't
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  → exit 1: "New Vulture debt is not authorized by the trusted base. Running --update in this
  branch cannot authorize it; land a reviewed grant first." 8 pack_lanes identities (5 banked by
  commit 8cff596b29 before this round, 3 banked by this round) have no grant in
  `quality/ratchet-authorizations.json` **at the merge base** — the two-merge rule makes this
  unfixable from this branch (grants read from base; grant edits are out of scope here). The
  failure predates this round (verified: identical gate failure at head 78ec199b).
- Reachability failure also pre-existed at 78ec199b (verified by stashing my diff); resolved here
  because the gate's own message sanctions baselining library-only surfaces.

## What might work next
- Land a reviewed vulture grant (8 exact identities, owner/issue/reason) in a separate merge, then
  re-run the gate on this branch — it should go green with the candidate ledger already complete.
- Wire the runner seam to `RunExecutionService.execute_node` in a composition root and add the
  Blast Door landlock/seccomp integration tests + egress-ratchet proof (issue's remaining ACs).
- Identify the "install split issue" consumers (unresolvable from supplied context) and migrate
  them to the lane seam; then the UI/Agent/API parity harness.
