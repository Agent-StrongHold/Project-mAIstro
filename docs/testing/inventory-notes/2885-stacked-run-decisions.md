---
inventory-delta:
  packages/hive-conductor/backend/tests: +11
---
# 2885 stacked dependent-Run decisions in Attention (+11)

Adds `packages/hive-conductor/backend/tests/test_stacked_run_decisions.py`
(+11 tests) verifying issue #2885's stacked dependent-Run decision contract
against the real Attention projection, FastAPI routes, #2828 durable
`SqliteDecisionStreamStore` (`FleetComms`), canonical `EventStore` /
`CanonicalEventPublisher`, and Workspace Agent chat turn:

- `test_stack_renders_as_one_attention_decision_in_dependency_order`: proves
  a 3-Run `parent_run_id` chain collapses into ONE `stacked_run_decision`
  item in Attention (no duplicate member `hitl_node_run` rows, no second
  decision stream) with dependency order, depth, and `can_approve` flags.
- `test_approve_all_approves_entire_stack_and_emits_correlated_events`:
  approves the whole stack, verifies Run-correlated `run.decision.approved`
  events and #2828 first-decision-wins idempotency on repeat.
- `test_approve_prefix_approves_1_and_2_and_leaves_3_pending`: proves prefix
  approval leaves later descendants pending (and unblocks child 3 once
  parents 1 and 2 are approved), while refusing a non-prefix selection that
  skips an undecided parent (HTTP 409).
- `test_deny_cascades_downward_only_and_writes_canonical_correlated_events`:
  proves denying Run 2 cascades auto-denial to descendants (Run 3, Run 4)
  without touching approved ancestors (Run 1) or sibling branches (Run 2b),
  writes canonical `run.decision.denied` + `run.decision.cascade_denied`
  events with exact `run_id` and `causation_id` correlation, and enforces
  first-decision-wins (HTTP 409 on overwrite attempts).
- `test_undecided_parent_cannot_be_approved_server_refused`: proves a node
  whose parent is undecided is server-refused (HTTP 409 naming the undecided
  parent).
- `test_rejection_reaches_workspace_agent_as_correction_on_next_turn`:
  proves #2828's `FleetComms.corrective_result` text reaches the Workspace
  Agent's next `run_chat_completion` turn verbatim, without bleeding into
  another Workspace.
- `test_decision_history_is_durable_and_survives_restart`: resets all
  in-process store caches and re-opens the SQLite decision stream, proving
  the resumed Attention session displays identical stack state, decision
  ids, audit history, and corrections.
- `test_deny_refuses_when_canonical_event_publisher_unavailable`: proves
  denial fails closed (HTTP 503) rather than silently succeeding without
  canonical cascade events.
- `test_workspace_isolation_refuses_foreign_member`: proves non-members
  receive HTTP 404 and cannot observe or decide another Workspace's stack.
- `test_route_validation_and_error_boundaries`: proves HTTP 403 on missing
  `dags.write`, HTTP 404 on unknown stack, HTTP 400 on missing target id,
  valid explicit `runIds` prefix approval, and HTTP 409 when trying to
  approve across denied nodes.
- `test_stacked_deadline_preservation_and_scoped_run_reader`: proves
  collapsed member HITL deadlines preserve `time_sensitive` urgency /
  `rising` status on the single stacked Attention item and verifies the
  canonical `ScopedRunReader.list_recent_runs` path.
