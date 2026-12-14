---
inventory-delta:
  packages/maistro-core/tests: +2
---
# 2827-fusion-fan-out-template-tests-unrecorded

Bookkeeping repair for #2827 found during the develop-sync round at merged
head `59456be83e` (develop `f5bf1e6b1d`): commit `cf5be8d228` ("repair(2827):
resolve the pack-driven lane graph template in fusion fan-out") added two
tests to `test_fusion_fan_out.py` without recording an inventory delta —
`test_lane_graph_id_resolves_the_registered_template` and
`test_lane_graph_id_without_template_store_fails_closed` (the template-driven
resolution and the fail-closed wiring for the `graph_template_store`
authority). No note accompanied that commit, so the recorded fusion deltas
(+56 +9 +9 +34 = +108) undercounted the branch's real core-test additions
(+110 measured node IDs vs `origin/develop` via `pytest --collect-only`)
by exactly these 2.

## Suite delta (+2)

`packages/maistro-core/tests` (+2): the two unrecorded `test_fusion_fan_out.py`
tests listed above. No test was added, removed, or modified by this note —
it only records what the branch already carries so
`check-suite-inventory.py` compares equal counts again
(expected 21070 + 2 = 21072 = collected).
