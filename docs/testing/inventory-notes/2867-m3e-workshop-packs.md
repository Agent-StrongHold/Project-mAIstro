---
inventory-delta:
  packages/maistro-design/tests: +8
---
# 2867-m3e-workshop-packs

Four M3-E workshop packs joined the registry as data (#2867): `plant_shop`,
`dog_training`, `social_media_workshop`, `novel_workshop` — one `PackId`
member plus one YAML manifest each, per the M7-A15 extension rule
(SPEC-093026-7a90). No test was added or removed; the +8 node IDs are pure
parametrization expansion of the two per-pack tests that iterate
`list(PackId)`:

- `test_catalog_is_instantiated_onto_canonical_goal_identity`
  (`TestRubricCatalogOntoGoal`): 8 → 12 cases.
- `test_pack_template_executes_as_run_noderun_attempt`
  (`TestCanonicalExecution`): 8 → 12 cases.

The other closed-enum-driven tests (`test_three_manifests_load_through_one_registry`,
`test_summaries_are_uniform_across_packs`, `test_pack_shapes_genuinely_differ`,
the `_THICK_CATALOGS` parametrizations) assert lengths or membership rather
than spawning a case per pack, so their counts did not move. The
`test_pack_shapes_genuinely_differ` body was rewritten in the same change to
replace a dead set-comprehension (computed, discarded) with a real assertion
of the fence-pattern grouping (12 packs → 9 distinct patterns, two expected
cohort collisions), which also does not change the collected count.

No compensating change: the drift is exactly 2 tests × 4 new packs, all
positive, all from the two parametrizations above.
