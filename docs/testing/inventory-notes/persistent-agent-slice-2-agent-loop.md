---
inventory-delta:
  packages/maistro-core/tests: +19
---
# persistent-agent-slice-2-agent-loop

Delta-key note: the original front matter recorded the sub-path
`packages/maistro-core/tests/agent_session`, which has no collection recipe in
`scripts/check-suite-inventory.py` (the ledger gates suite keys, and the
`maistro-core/tests` recipe already collects this subdirectory). The key was
repaired to the parent suite in the #3196 production-wiring change; the
count is untouched.

Added `packages/maistro-core/tests/agent_session/test_agent_loop.py`
(+19 tests, 0 removed) — the conversation-loop acceptance suite for
persistent-agent slice 2 (issue #3221, epic #3220; spec
`docs/architecture/persistent-agent.md` §7 step 2). Complements slice 1's
store conformance suite (`test_agent_session_store_conformance.py`, +16×3
backends, unchanged).

Coverage:

- ACTIVE gate: `handle_turn` refuses CLOSED and PAUSED sessions with
  `InvalidTransition` (nothing applied, nothing appended, no audit rows),
  missing sessions with `SessionNotFound`, and a foreign
  `(user_id, workspace_id)` pair with `AgentSessionError`.
- Turn recording: the user turn is appended to the conversation store at
  most once per `turn_id` (retried delivery does not double the history);
  ownership is the pair the session verified (a foreign reader sees an
  empty history). The interpreter's `LoopContext` carries fresh focus,
  recent history, and only ACTIVE goals.
- Goal changes, applied as the user: `goal.create` lands revision 1 with
  the draft's author rewritten to `user:<id>` attribution and the audit
  reason carrying turn_id + goal_id + the interpreter's reasons;
  `goal.revise` retries exactly once on `GoalRevisionConflict` (stale
  interpreter pointer → fresh read → append at revision 3, `retried`
  recorded in the action detail); a ghost-goal revision is audited FAILED,
  never swallowed; `goal.retire` moves the goal to CANCELLED through
  `transition_goal` with the user as the recorded actor and a
  `GoalTransitionRecord` from ACTIVE.
- Task changes: `task.create` submits through the real `TaskQueue` with
  `user_id` + `workspace_id` + an idempotency key derived from
  (session, turn, index) — a replay of the same turn re-derives the same
  key; goal linkage rides `program_context` and the audit reason;
  `TaskPolicyDenied` (real wired acceptance policy) is audited as a FAILED
  action, leaves no receipt behind, and costs the turn none of its other
  changes.
- Focus document: whole-document replacement that starts from the live
  document (keys the loop did not write survive), `last_turn` summary
  names what applied and what failed.
- Per-session serialization: two concurrent `handle_turn`s on one session
  never overlap interpretation or focus writes (in-flight counters on the
  real in-memory store and the scripted interpreter assert max = 1).
- `observe`: reads the owner's task receipts (fail-closed exact-owner
  `list_tasks`), records the `last_observed` focus snapshot, wakes the
  real `GoalReconciler` exactly once per goal for new terminal task
  evidence (`WakeReason.EVIDENCE_UPDATED`) and terminal Run evidence
  (`WakeReason.RUN_TERMINAL`), never transitions a goal (canonical goal
  still ACTIVE, transition history empty — `goals/store.py:107`'s hard
  rule), and refuses an inactive session. Run evidence round-trips through
  the real `InMemoryRunStore` (Run admitted QUEUED against the goal,
  transitioned RUNNING → COMPLETED, provenance pinning the task receipt)
  and the real `ScopedRunReader` (workspace + project membership
  decisions); the receipt lookup and the scoped recent list are deduped.

Runtime paths: everything is the shipped seam set — `ScopedGoalStore` over
`maistro.goals.store.InMemoryGoalStore` behind `InMemoryWorkspaceStore`
authorization (creator-as-OWNER principal), default `TaskQueue` (plus a
wired acceptance policy for the denial leg), owned `InMemorySessionStore`
history, real `GoalReconciler` over the reference
`maistro.goals.reconciliation.InMemoryGoalStore` (wake facts asserted in
the store they land in), real `InMemoryRunStore` + `ScopedRunReader` +
`InMemoryProjectScopeStore`. The one stand-in is `ScriptedInterpreter`
(the `ConversationInterpreter` protocol's purpose: the LLM adapter is
slice 3+). Task and Run terminalization walk their real state machines
(QUEUED → PLANNING → CODING → COMPLETED; QUEUED → RUNNING → COMPLETED).

Name-collision discipline (two `InMemoryGoalStore` classes, two
`GoalStatus` classes in the tree): the canonical goals store is imported
from `maistro.goals.store`, the reconciliation store as
`InMemoryReconciliationStore`, `GoalStatus` only from `maistro.goals`.

Source: `packages/maistro-core/src/maistro/agent_session/loop.py` (the
`AgentLoop` service, `ConversationInterpreter` protocol, turn/context/
interpretation/outcome dataclasses), exported from
`maistro.agent_session.__init__`.
