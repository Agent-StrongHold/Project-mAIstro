---
inventory-delta:
  packages/hive-conductor/backend/tests: +16
---
# 2885 stacked dependent-Run decisions in Attention (+16)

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
- `test_transient_event_store_outage_heals_on_retry_with_exact_causation`:
  failure-injection regression for ADR-081226-7248's outbox/reconciliation
  rule — a deny whose direct canonical append raises a transient OSError
  still commits its decision (fail-closed HTTP 503), and retrying the same
  deny reconciles the missing event idempotently (no duplicates) with exact
  `decision_id` / `causation_id` correlation. Falsified against the
  pre-repair service: the raw OSError escaped and the event stayed missing.
- `test_approve_event_outage_heals_on_retry`: same outbox duty for the
  approve path — an approve_all whose mid-stack append fails commits the
  earlier approvals; the retry heals the missing approval event (no
  duplicates) while finishing the remaining targets.
- `test_cascade_event_outage_heals_causation_after_restart`: failure-injection
  regression — the cascade append fails after the direct denial landed; both
  decisions survive a (cached-handle reset) restart, and the retry heals the
  missing cascade event with causation pointing at the direct event written
  by the previous process (causation is derived from the durable decision
  record, not in-memory emission state).
- `test_concurrent_stack_decisions_serialize_on_one_stack_lock`: concurrency
  regression — two concurrent decisions on ONE stack are serialized by the
  per-(workspace, root) lock: both actions enter concurrently, but the second
  cannot interleave validation/emission/outcome rebuild, and canonical
  emissions never overlap. Falsified with the lock removed: phases interleave
  (`list, list, emit…`) and emissions overlap.
- `test_correction_lookup_failure_degrades_to_no_section`: resilience
  regression — a corrections lookup that raises (broken decision stream)
  degrades the Workspace Agent's turn to a prompt WITHOUT the corrections
  section instead of failing the chat; proven through the real
  `run_chat_completion` flow after a real denial with the lookup faulted.

Repair note (this round): canonical stacked-decision events now carry
`stkdec-<decision_id>` ids derived from the durable #2828 record, and every
decide action first reconciles the stack's decided nodes through the
canonical store's event-id dedupe — the ADR-081226-7248 outbox/reconciliation
strategy. A committed decision under a transient event-store outage can no
longer permanently lack its event, and cascade causation is exact across
attempts and restarts.

CI-repair note (2026-12-15, round @ 1d8996fd96): the merge-queue red on
`coverage (root gates tree)` was reproduced locally under the producer's
exact command shape (`coverage run --source=scripts -m pytest tests/
--timeout=30`): `test_the_registered_production_inventory_verifies` measured
40.7s under the tracer — over the 30s per-test ceiling (CI job 152326370148:
"Timeout (>30.0s) from pytest-timeout"), which starved the coverage-gate job.
Both full-derivation tests in `tests/test_capture_baseline_provenance.py`
now carry `@pytest.mark.timeout(120)`, the repo's documented per-test ceiling
pattern (see the identical comment and precedent in
`tests/test_credential_authority.py`); the tests still fully execute and must
still pass, and the producer file re-passes under the exact producer
condition (37 passed, traced, `--timeout=30`). No test added or removed —
suite inventory unchanged (21 suites match).
