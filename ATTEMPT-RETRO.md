## What I tried

- Read the prior verify round's logs (`769dba709c…/check-*.log`): only
  `check-suite-inventory.py` failed (DRIFT +8, `packages/maistro-design/tests`).
  Re-ran it at head f7d4a0cb02 — reproduced exit 1, expected 773 vs collected 781.
- Traced the +8: two `@pytest.mark.parametrize("pack_id", list(PackId))` tests
  (`test_catalog_is_instantiated_onto_canonical_goal_identity`,
  `test_pack_template_executes_as_run_noderun_attempt`) expanded 8→12 cases
  from the 4 new PackId members; no test added/removed.
- Ran the vulture gate with CI's exact argv (`scripts/check-vulture-baseline.py
  packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) — it also
  failed: 3 new unbanked identities (`INVENTORY_SNAPSHOT`, `CURRICULUM_OUTLINE`,
  `MANUSCRIPT` enum members, artifacts.py:85-87). The M7-A15 cohort's kinds pass
  via the `_VULTURE_PACK_ARTIFACT_KINDS` scan-input tuple in packs/__init__.py,
  not the ledger — so I extended that tuple instead of amending
  `quality/vulture-baseline.json` (no ledger edit needed; findings eliminated).
- Rewrote `test_pack_shapes_genuinely_differ`: the branch diff had left a dead
  set-comprehension (computed, discarded) plus a duplicated assert; replaced
  with an assigned fence-pattern map and `assert len(set(...)) == 9` (12 packs,
  9 distinct patterns). Proved non-vacuous: mutating plant_shop's evaluate
  fence in-process moves the count 9→10 and the assertion fails.
- Recorded the inventory delta: `scripts/check-suite-inventory.py --update
  --note 2867-m3e-workshop-packs`, then wrote prose explaining the +8 as pure
  parametrization expansion with no compensating change.
- Verified acceptance explicitly (script in /tmp, not the tree): the 4 manifests'
  canvas/commerce/catalog shapes match the issue bullets; weights sum to 1;
  `version: 1.0.0` semver + declared execute_backends are the pack-substrate
  analogue of "required packages and version ranges" (epic's JSON-pattern
  importer from #2866 does not exist in-tree; M7-A15/SPEC-093026-7a90 is the
  accepted data-only substrate — reconciliation documented in the note/report);
  snapshot export→`pack_from_snapshot` round-trip is byte-identical for all 4
  packs; per-pack canonical Run→NodeRun→Attempt integration tests pass 12/12.

## What worked

- Scan-input repair over ledger amendment: vulture now reports
  `1196 reviewed identities -> 1196 findings`, exit 0.
- Inventory note recorded: targeted and full-tree gates both `ok` (781; 21 suites).
- Full maistro-design suite: 780 passed, 1 skipped (73s). test_packs.py: 112 passed.
- mypy with CI's exact 10-package argv: "Success: no issues found in 1215 files".
- ruff check/format --check, promotion surface, radon baseline, reachability,
  direct effects, cross-package imports, monorepo layout, backlog consistency:
  all exit 0.

## What didn't

- The branch's own diff had two real (if small) defects beyond the gate drift:
  the dead comprehension in `test_pack_shapes_genuinely_differ` and the missing
  `_VULTURE_PACK_ARTIFACT_KINDS` entries — both fixed in this repair.
- The 3 new payload kinds ship schema-less: `payload_model()` returns None and
  judged emissions fail closed (contracted behavior, tested for thin packs).
  No in-repo runtime caller of `parse_thesis_artifact`, so this blocks nothing
  today; thickening via a pack version bump remains the sanctioned route.

## What might work next

- If a reviewer wants judged artifacts for the new packs validated, add
  payload models (InventorySnapshot/CurriculumOutline/Manuscript) + whitelist
  entries + a pinning test mirroring `test_cohort_payload_kinds_are_named_and_registered`,
  then bump the manifests to 2.0.0.
- The epic's JSON Workspace-pattern importer (#2866 BookMaker substrate) is
  not in-tree; when it lands, these patterns may need JSON exports too.
