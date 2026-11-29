---
inventory-delta:
  packages/maistro-design/tests: +45
---
# 1614-pack-extension-cohort

M7-A15 (#1614): the open pack cohort lands in the one domain-pack registry,
and the maistro-design suite grows by 45 node IDs to prove it.

Where the +45 comes from:

- `TestOneRegistry` now asserts eight manifests load through `PackRegistry.
  builtin()` — the three #793 packs plus the five #1614 cohort packs
  (`website`, `novel`, `training_program`, `interactive`, `small_business`),
  each a new parametrized identity in the registry listing test.
- `TestPackExtensionRule` (new, 13 IDs): the extension rule's fail-closed
  rejections — a pack missing a rubric catalog, missing a graph template, a
  dimension missing weight/anchors/method (five parametrized mutations), a
  graph shape missing entry/name/nodes/edges (four parametrized mutations),
  the cohort's exact backend bindings, the foreign-harness seam-exists proof
  (the backend is only bindable because #1613 landed it in-tree), and the
  named payload schemas for the cohort's judged artifacts.
- `TestCohortSharesGoalIdentity` (new, 1 ID): the acceptance identity proof —
  one Goal executed under `website` and under `small_business` shares the
  canonical Workspace/Project/Goal/Run identity scheme while the two packs'
  Graph shapes and Rubric catalogs genuinely differ, and each pack persists
  its own judged payload on the same Goal.
- Parametrize widenings from three packs to `list(PackId)` (eight): rubric
  catalog instantiation onto canonical Goal identity (+5), and canonical
  Run/NodeRun/Attempt execution per pack template (+5).
- `TestThickCatalogContract` / `TestThickCatalogsAsRubricRevisions` /
  `TestArtifactPayloadSchemas` parametrize over `_THICK_CATALOGS`, which
  grew from three shipped catalogs to eight (+5 each on thickness, weight-sum,
  rubric-revision instantiation, and thesis persist; the persist test also
  pins the cohort's 1.0.0 release versions against the thick three's 2.0.0).
- `TestSelectorListing` stays two IDs but now covers eight uniform summary
  entries; `test_pack_shapes_genuinely_differ` pins eight distinct content
  hashes and eight distinct fence-phase patterns.

No test was deleted and no suite lost IDs: the delta is purely additive
coverage of the new cohort plus the widened parametrizations. The hive-
conductor route test (`test_design_packs_route.py`) renamed one test and
widened its expected pack-id set in place — its collected count is unchanged,
which is why `packages/hive-conductor/backend/tests` shows no delta.

The vulture scan input grew with the new payload fields; the new names are
carried in the established in-source whitelist
(`maistro_design/packs/__init__.py`, the #985 pattern) so the per-identity
ledger is untouched — no `quality/*.json` rows were added or amended.
