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

## CI-repair round: AC-state decision mandate (no test-count delta)

The merge-queue evaluation failed `Quality / Acceptance state` on the
decision mandate: this change materially rewrote SPEC-093026-7a90's Decision
section (extension rule + novel identity supersession) without closing the
evidence gap the mandate demands. Reproduced locally with CI's exact
invocation (`check-ac-state.py --run-tests --ratchet --mandate efa17c26…`)
against a migrated pg18 schema: exit 1, `decisions materially touched: 9,
unproven and not declared so: 9` — one of them (SPEC-093026-7a90) genuinely
this change's edit; the other eight are code-fence reflows that landed on
develop after this branch's base (commit 87d4327bd3's doc reflow), which a
merge with the queue base dissolves.

Repair — owned evidence, the mandate's first-listed closure: the spec now
declares **AC-11** (extension rule: fail-closed manifest metadata + cohort
loads through the one registry + shared canonical identity, no pack-owned
identity), anchored at `ac-modules: AC-11: 'maistro_design.packs'` and proven
by `@pytest.mark.ac("SPEC-093026-7a90/AC-11")` on seven existing tests in
`packages/maistro-design/tests/test_packs.py` (rubric-catalog and graph
fail-closed rejections, enum+manifest pairing, cohort backends, the #1613
harness-seam proof, named payload schemas, and the website/small_business
shared-identity Run proof). No test was added, removed, or renamed — the
seven carry new markers only — so this note's `inventory-delta` above is
unchanged and both suites' recorded counts still match.
