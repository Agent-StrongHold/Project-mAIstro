---
inventory-delta:
  packages/hive-conductor/backend/tests: +9
---
# 2870-diff-coverage-degenerate-paths

Nine new node IDs pin the degenerate paths of the #2870 stacked-generation
surface — the same seams the 2026-12-14 hosted diff-coverage failure named
(`routes/evolution.py` 221/229/237-240/270, `services/attention.py`
127-128/134, `services/evolution.py` branch arcs at 48/1123/1142/1197/1211/
1240/1248, `services/evolution_graph.py` 2554) — through the real paths, not
fakes of them:

- `test_evolution_generation_stack.py` (+8):
  - the generation routes' honest failure mapping (AC-23): listing with a
    started service returns the snapshot; anonymous approve-all is refused
    403 with nothing recorded; an unstarted service answers 503 for both
    approve-all and decide; an absent stack maps KeyError to 404;
  - Attention stays silent on a broken stack read (degradation, no faked
    decision) and on a stack belonging to a foreign workspace (no Run-ID or
    href leak across workspaces) (AC-22);
  - the delegated cadence principal refuses absent/blank Workspace ids and
    strips a padded real id to the same stable `workspace-agent:` principal
    (AC-10);
  - with a real admitted generation and the canonical owner degraded (no run
    store), the stack seams answer honest absence — empty listing, KeyError
    refusals the routes map to 404 — never a fabricated stack (AC-20);
  - generation-head recovery without a Workspace answers None (AC-20);
  - a pending stack beneath a recorded rejection keeps the rejection
    correction in the gate reason the Agent's tick reads (AC-21);
- `test_evolution_pack_search.py` (+1): a second pack generation is admitted
  as a canonical child of the first through the production
  `run_canonical_pack_search_cycle` with `parent_run_id`, carrying the
  `post_terminal_child` identity-bound provenance fact (AC-11).

All markers reuse criteria already declared in the ADR-113026-8c41 amendment
(Decision §6, AC-10…AC-23); no new criterion is claimed and no ledger row
changes.

Two branch arcs stay partially covered by design and are unreachable through
real paths, recorded here rather than faked: `services/evolution.py` 1047
(a principal resolves to None only for a blank workspace, which
`InMemoryProjectScopeStore.create_root` refuses to give a Root Project, so
`_resolve_cadence_actor` cannot reach the branch over a real scope row) and
1264 (the `pending_generation_stack` stack-None recheck sits behind a gate
that already consulted the same stack and returned). Forcing either would
require mocking the exact condition the branch guards, which would test the
mock, not the seam.
