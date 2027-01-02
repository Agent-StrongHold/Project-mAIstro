---
inventory-delta:
  packages/maistro-core/tests: +1
  packages/maistro-turing/tests: +19
---
# 2947-endogenous-task-proposals

Slice 4 of epic #27 (`turing-endogenous-task-proposals`): endogenous task
proposals become ordinary authorized work through the M3 control plane. Two
suites grew; nothing was removed, moved, or renamed, so no compensating change
is hidden in these numbers. One existing core test,
`test_agent_surface_mutation_contracts`, was edited in place to add
`(AgentBacklogSurface.create_item, "actor")` to its keyword-only contract
table and does not change the count.

`packages/maistro-turing/tests/test_initiative.py` (new, 19) pins the slice's
five acceptance criteria against the new `maistro_turing.initiative` surface:

- Traceability (AC1): `test_proposal_is_a_canonical_goal_of_the_root_agent_traceable_by_an_auditor`
  and `test_backlog_proposal_is_an_ordinary_item_that_competes_for_selection`
  pin that a proposal is a Goal / backlog item like any other, read back
  through the canonical seam with the extension named as revision author or
  item source. `test_no_private_work_list_or_scheduler_is_introduced` is the
  structural half: an AST scan of the module code for containers, stateful
  classes, scheduling calls, execution imports, or admitted work.
- Execution only through the spine (AC2):
  `test_proposal_admits_no_work_and_the_ordinary_reconciler_picks_it_up`,
  `test_refusing_a_proposal_refuses_the_work_end_to_end`,
  `test_refusal_through_the_turing_surface_only_touches_its_own_proposals`,
  `test_a_refused_creation_writes_nothing`.
- Canonical wakes (AC3): `test_the_wake_behind_a_proposal_is_the_canonical_bridges`
  (the one `WakeFact` is the bridge's, undispatched) and
  `test_over_a_raw_seam_the_proposal_wakes_nothing_itself`.
- Cross-Workspace isolation (AC4):
  `test_one_workspaces_proposals_cannot_consume_another_workspaces_budget_or_leases`
  and `test_backlog_proposals_and_leases_are_workspace_scoped`.
- Bounded cardinality (AC5): `test_runaway_drives_cannot_exhaust_the_work_surface`,
  `test_runaway_backlog_proposals_are_bounded_and_human_items_still_land`,
  `test_the_bound_is_a_projection_of_canonical_state_not_a_counter`,
  `test_the_bound_is_shared_across_both_proposal_paths` (one envelope over
  Goals and items: spending the bound through one path closes the other,
  each side counted under the identity that store authorizes — the Goal seam
  for the Workspace principal, the surface for the agent actor — and the
  count requires `principal_id` alongside `goals`, never an identity the
  seam would refuse), and
  `test_scan_exhaustion_refuses_admission_instead_of_undercounting` (a
  Workspace whose Goals run past the scan bound hides older proposals from
  the newest-first scan, so the count is a floor; admission is refused and
  nothing written rather than admitted on an unverifiable count).
- Composition discipline: `test_initiative_composes_only_onto_an_install_that_declares_it`,
  `test_composition_refuses_lookalike_seams_and_blank_identity`, and
  `test_refuse_refuses_a_blank_goal_id_before_touching_the_record` — a
  repair that pins `refuse_goal_proposal` validating the `goal_id` it was
  given: it validated `principal_id` twice, once under the `goal_id` label,
  so a blank id slipped past the surface to the store.

`packages/maistro-core/tests/backlog/test_agent_surface.py` (+1):
`test_create_is_an_attributed_write_that_fails_closed` pins the new
`AgentBacklogSurface.create_item` — the authorized create path proposals file
through — as a write that fails closed for viewers and strangers with nothing
written on refusal.
