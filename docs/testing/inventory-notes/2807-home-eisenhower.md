---
inventory-delta:
  packages/hive-conductor/backend/tests: +13
---
# 2807 personal Eisenhower priority projection on Workspace Home (+13)

Adds `packages/hive-conductor/backend/tests/test_home_eisenhower.py` (+13 tests)
verifying issue #2807's personal Eisenhower priority projection over canonical
Attention, Goal, Backlog, Project, and Home composition services:

- `test_fail_closed_authorization_and_revocation_clears_projection`: verifies
  anonymous 401, non-member 404 (no existence oracle), member read, and
  immediate 404 across all Home priority endpoints after membership revocation.
- `test_two_projects_two_users_shared_object_conflicting_preferences`: verifies
  two canonical Projects, two users with conflicting personal overrides
  (item-only vs preference scope) on a shared canonical object, identical
  canonical facts, Project filtering (and 404 on unknown Project), and override
  reset without disturbing the other user.
- `test_critical_attention_stays_above_matrix_after_override_and_when_hidden`:
  verifies `#1049` tier ordering and that critical Attention items remain in
  `critical_items` above the fold even after overriding to `defer` and hiding
  the Eisenhower matrix widget.
- `test_deadline_crossing_with_controlled_clock_promotes_to_decide_now`:
  verifies controlled-clock deadline crossing into the 24h horizon promotes an
  item from `schedule` to `decide_now` (`time_sensitive` + critical escalation)
  and distinguishes `unknown` from `low`.
- `test_personal_overrides_survive_restart_with_persisted_store`: verifies
  personal overrides, provenance, and UI preferences survive process restart
  against a real SQLite `PersistedStore`.
- `test_stale_revision_and_concurrent_canonical_answer_removes_from_both_projections`:
  verifies HTTP 409 on stale `expectedRevision`, canonical HITL settlement via
  `/v1/hitl/{run}/{node}/answer` removes the item from both Attention and Home
  Eisenhower projections on refresh, and subsequent override attempts refuse
  with 409 `item_gone_or_answered`.
- `test_snooze_is_not_answer_and_severity_escalates_through_snooze`: verifies
  personal snooze does not answer canonical HITL, severity and deadline
  escalation break through snooze into critical escalation, and unsnooze clears
  the preference.
- `test_dismiss_suggestion_does_not_learn_preference_and_move_does_not_mutate_source`:
  verifies moving to `delegate` never mutates canonical Backlog state and
  dismissing an adaptive suggestion writes zero priority preference rules.
- `test_pin_to_home_references_same_canonical_resource_and_viewer_cannot_pin`:
  verifies Pin to Home references the exact canonical resource without copying
  and viewer members see `viewer_can_pin=False` without `pin_to_home`.
- `test_source_outage_reports_unavailable_with_last_synced_and_distinct_empty_states`:
  verifies healthy `empty`, degraded `unavailable` carrying prior `synced_at`
  (not zero), and distinct `no_authorized_projects` state.
- `test_goal_outcomes_dependencies_and_restricted_project_exclusion`: verifies
  Goal outcome grouping, linked Goal importance + downstream dependency urgency
  evidence refs, and fail-closed exclusion of restricted Project items and
  counts.
- `test_http_snooze_stale_conflict_overdue_deadline_and_multi_source_degradation`:
  verifies HTTP snooze route (409 stale + 200 live), overdue HITL urgency, and
  multi-source outage degradation.
- `test_route_not_visible_404_attention_goal_evidence_and_scoring_branches`:
  verifies `WorkspaceNotVisible` 404 handling on all Home priority mutation
  routes, `goal_id` propagation in HITL Attention evidence, and deterministic
  Eisenhower scoring/action helper branches.
