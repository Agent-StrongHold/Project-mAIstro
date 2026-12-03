---
inventory-delta:
  tests/: +7
---

# Project-first Workspace composition contract tests (#2551, ADR-120326-b51e)

Seven new collected cases in `tests/test_project_first_workspace_contracts.py`,
one per binding claim the new contract records make. No existing test is
removed or weakened; no production code changes.

- `test_owner_html_is_byte_identical_reference` (+1): the owner design
  (`docs/product/reference/rooted-craft-co.html`) stays byte-for-byte the
  versioned asset — pinned Git blob `edf8f77d2ae44e96f8fb4611ac2eac7be1bdfad3`
  and SHA-256 `c619b13fe28ae87b65fc87d7078391501d3d254161b18abaaf7a0385498bf05b`
  — and stays an inert fixture (no `fetch`, no external `script src`), so its
  simulated actions can never become production behavior.
- `test_acceptance_reference_identifies_fixture_only_content` (+1): the
  acceptance reference names the pinned hashes, the simulated ledger/approvals
  fixtures, the external font links, and the canonical-state/visual-regression/
  e2e requirements that replace them.
- `test_conformance_pins_match_canonical_authorities` (+1): the spec's
  machine-readable pin block names exactly the five canonical authorities with
  their governing ADRs, decides A2UI/AG-UI as non-authority explicitly, pins
  the agent boundary, layout-ownership default, migration rule, and the
  implementation children #2552–#2557.
- `test_registry_records_validate_and_cite_active_authority` (+1): both new
  registry records validate (`maistro_registry.validator.validate_file`), and
  the accepted decision's governing fields (`substrate`/`implements`) resolve
  only to active authority — the citation-gate rule (#374) applied to the
  records this change introduces; the Proposed A2UI pair stays navigational.
- `test_migration_inventory_rows_carry_required_dispositions` (+1): every row
  of `PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md` carries owner issue,
  existing functionality, release/security disposition, contextual entry and
  deletion proof, with a floor on the row count.
- `test_cutover_plans_carry_project_first_amendment` and
  `test_contract_cross_references_children_and_governing_records` (+2): the
  two cutover plans carry the owner-correction notice deferring page-shape
  authority, and the composition contract cross-references every
  implementation child, the integrated/UAT/retirement owners, and the
  governing ADRs while asserting no second capability registry or backend
  authority.
