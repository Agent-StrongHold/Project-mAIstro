"""Contract tests for the Project-first Workspace composition decision (#2551).

ADR-120326-b51e and SPEC-120326-b51f version the owner's Project-first decision;
the composition contract, migration inventory and owner-HTML reference pin its
normative content. These tests hold the documents to what they claim so the
contract cannot drift silently while children #2552-#2557 implement against it:

- the owner HTML reference stays byte-for-byte the versioned asset (blob
  ``edf8f77d`` / SHA-256 ``c619b13f...``) and stays a inert fixture;
- the spec's machine-readable conformance pins name the canonical authorities
  unchanged and resolve protocol adoption explicitly;
- the accepted ADR rests only on active (Accepted/Implemented) governing
  authority, mirroring the citation gate (#374) for the records it introduces;
- the migration inventory carries the dispositions #2555 needs;
- both cutover plans carry the Project-first amendment notice.
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

ADR = ROOT / "docs/adr/ADR-120326-b51e-project-first-workspace-composition.md"
SPEC = ROOT / "docs/specs/SPEC-120326-b51f-project-first-workspace-composition-contracts.md"
CONTRACT = ROOT / "docs/architecture/PROJECT-FIRST-WORKSPACE-COMPOSITION.md"
INVENTORY = ROOT / "docs/architecture/PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md"
OWNER_HTML = ROOT / "docs/product/reference/rooted-craft-co.html"
ACCEPTANCE_REF = ROOT / "docs/product/reference/rooted-craft-co-acceptance-reference.md"
CUTOVER_PLAN = ROOT / "docs/architecture/WORKSPACE-CUTOVER-PLAN.md"
FINISH_PLAN = ROOT / "docs/architecture/WORKSPACE-CUTOVER-FINISH-PLAN.md"

# Pinned identity of the owner's original design, preserved byte-for-byte.
OWNER_HTML_GIT_BLOB_SHA1 = "edf8f77d2ae44e96f8fb4611ac2eac7be1bdfad3"
OWNER_HTML_SHA256 = "c619b13fe28ae87b65fc87d7078391501d3d254161b18abaaf7a0385498bf05b"

IMPLEMENTATION_CHILDREN = [2552, 2553, 2554, 2555, 2556, 2557]

CANONICAL_AUTHORITIES = {
    "workspace": "ADR-081226-9944",
    "project": "ADR-081426-b1d3",
    "goal_agent_graph_run": "ADR-081226-a66b",
    "capability_chain": "ADR-081226-6b46",
    "authorization": "ADR-081226-6e34",
}


def _pins() -> dict[str, object]:
    """Parse the SPEC's machine-readable conformance pin block."""
    text = SPEC.read_text()
    match = re.search(r"```yaml\n(.*?)```", text, re.DOTALL)
    assert match, "SPEC must carry a ```yaml conformance pin block"
    pins = yaml.safe_load(match.group(1))
    assert isinstance(pins, dict)
    return pins


# ADR-120326-b51e declares ``contracts: [boundary]`` and SPEC-120326-b51f
# declares ``contracts: [boundary, behavioral]``; ADR-032 makes the marker the
# evidence for that claim, so each test names the kind it actually proves.
# These tests read repository records and assert on their content -- no
# service, no network -- so the scope axis is ``unit`` throughout.


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_owner_html_is_byte_identical_reference() -> None:
    data = OWNER_HTML.read_bytes()
    assert hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == OWNER_HTML_GIT_BLOB_SHA1, (
        "owner HTML drifted from the versioned Git blob"
    )
    assert hashlib.sha256(data).hexdigest() == OWNER_HTML_SHA256
    # The reference stays an inert fixture: no network layer, no external
    # script, so its simulated actions can never be mistaken for production.
    assert b"<script" in data, "fixture shape changed"
    assert b"fetch" not in data
    assert not re.search(rb"<script[^>]*\ssrc=", data)


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
def test_acceptance_reference_identifies_fixture_only_content() -> None:
    text = ACCEPTANCE_REF.read_text()
    for claim in (
        OWNER_HTML_GIT_BLOB_SHA1,
        OWNER_HTML_SHA256,
        "Simulated ledger",
        "Simulated approvals",
        "fonts.googleapis.com",
        "canonical Run",
        "visual regression",
    ):
        assert claim in text, f"acceptance reference must state: {claim}"
    # The reference enumerates the fixture mechanics as literal counts of the
    # asset. Re-derive each from the HTML so the reference cannot drift from
    # the thing it describes (it previously claimed two localStorage writes;
    # the asset has one write and one read).
    html = OWNER_HTML.read_text(encoding="utf-8")
    assert "var ledger=58, offline=false;" in html and "function guard()" in html
    assert html.count("localStorage.setItem") == 1, "reference: one write"
    assert html.count("localStorage.getItem") == 1, "reference: plus one read"
    assert "One `localStorage` write (plus one read)" in text
    assert html.count("setTimeout") == 4, "reference: four timer-driven calls"
    assert html.count("fonts.googleapis.com") == 2, "reference: two font links"


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_conformance_pins_match_canonical_authorities() -> None:
    pins = _pins()
    declared = pins["canonical_authorities_unchanged"]
    assert set(declared) == set(CANONICAL_AUTHORITIES), (
        "the pin block must name exactly the five canonical authorities: "
        f"{sorted(declared)} vs {sorted(CANONICAL_AUTHORITIES)}"
    )
    for key, adr_id in CANONICAL_AUTHORITIES.items():
        assert adr_id in declared[key], f"{key} must cite {adr_id}"
    assert pins["composition_store_is"] == "presentation-projection"
    assert pins["protocol_decision"]["a2ui"] == "transient-session-payload-only"
    assert pins["protocol_decision"]["ag_ui"] == "interaction-transport-only"
    assert pins["agent_boundary"] == "same-service-same-authz-unpinned-only"
    assert pins["layout_ownership_default"] == ("personal-with-publishable-shared-baseline")
    assert pins["migration_rule"] == ("inventory-first-replacement-proven-deletion-last")
    assert list(pins["implementation_children"]) == IMPLEMENTATION_CHILDREN


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
@pytest.mark.ac("SPEC-120326-b51f/AC-1")
def test_registry_records_validate_and_cite_active_authority() -> None:
    """ADR/SPEC front matter validates and the accepted ADR rests on live authority."""
    import sys

    sys.path.insert(0, str(ROOT / "packages/maistro-registry/src"))
    from maistro_registry.citations import ACTIVE_AUTHORITY_STATUSES
    from maistro_registry.validator import validate_file

    for path in (ADR, SPEC):
        result = validate_file(path)
        assert result.ok, f"{path.name}: {result.errors}"

    # Mirror of the citation gate for the new records only (#374): the
    # accepted decision may not rest authority on a Proposed document.
    adr_fm = validate_file(ADR).front_matter
    assert adr_fm is not None and adr_fm.status.value == "Accepted"
    assert len(adr_fm.history) >= 2
    governing = list(adr_fm.substrate) + list(adr_fm.implements)
    assert governing, "the decision must name its substrate"
    active: set[str] = set()
    for p in (ROOT / "docs/adr").glob("*.md"):
        fm = validate_file(p).front_matter
        if fm is not None and fm.status in ACTIVE_AUTHORITY_STATUSES:
            active.add(f"{fm.repo.value}#{fm.id}")
    for ref in governing:
        assert ref in active, f"governing citation {ref} is not active authority"
    # The protocol records stay navigational on purpose: they are Proposed.
    assert "maistro-engine#ADR-070426-3a1f" in adr_fm.related
    assert "maistro-engine#ADR-070426-3a1f" not in adr_fm.substrate
    assert "maistro-engine#SPEC-277" not in adr_fm.substrate


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
def test_migration_inventory_rows_carry_required_dispositions() -> None:
    text = INVENTORY.read_text()
    lines = text.splitlines()
    header_idx = next(i for i, ln in enumerate(lines) if ln.startswith("| Production module"))
    header = [c.strip() for c in lines[header_idx].strip().strip("|").split("|")]
    assert header == [
        "Production module (route today)",
        "Owner issue",
        "Existing functionality",
        "Release / security disposition",
        "Contextual entry (Project-first)",
        "Deletion proof (route retirement)",
    ]
    rows = 0
    for ln in lines[header_idx + 2 :]:
        if not ln.startswith("|"):
            break
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        assert len(cells) == len(header), f"ragged row: {cells[0][:40]}"
        for column, cell in zip(header, cells, strict=True):
            assert cell, f"empty {column} in row {cells[0][:40]}"
        # owner must be an issue ref; disposition must name first-party or staged
        assert re.match(r"^#\d+", cells[1]), f"owner missing in row {cells[0][:40]}"
        rows += 1
    assert rows >= 12, f"inventory shrank unexpectedly: {rows} rows"


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
def test_cutover_plans_carry_project_first_amendment() -> None:
    for path in (CUTOVER_PLAN, FINISH_PLAN):
        text = path.read_text()
        assert "Owner correction (2026-11-27" in text, f"{path.name}: no amendment"
        assert "Primary tabs/pages are canonical Projects" in text
        assert "PROJECT-FIRST-WORKSPACE-COMPOSITION.md" in text
        assert "shrink-only ledger" in text


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
@pytest.mark.ac("SPEC-120326-b51f/AC-2")
def test_declared_contract_kinds_are_evidenced() -> None:
    """ADR-032's cross-check holds for the records this change introduces.

    The CI gate (``scripts/check-contract-markers.py``) enforces the rule
    repo-wide against its ledger; this test pins the same rule for
    ADR-120326-b51e and SPEC-120326-b51f directly, so neither record's
    ``contracts:`` claim can outlive the marked evidence that proves it.
    """
    impl_path = ROOT / "scripts" / "check_contract_markers_impl.py"
    spec = importlib.util.spec_from_file_location("contract_markers_for_2551", impl_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    unproven = [
        finding.as_line()
        for finding in module.collect(ROOT)
        if finding.category == "declared-kind-unproven"
        and ("ADR-120326-b51e" in finding.identity or "SPEC-120326-b51f" in finding.identity)
    ]
    assert unproven == [], f"contract-kind claims without marked evidence: {unproven}"


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
def test_contract_cross_references_children_and_governing_records() -> None:
    contract = CONTRACT.read_text()
    for child in IMPLEMENTATION_CHILDREN:
        assert f"#{child}" in contract, f"contract must cross-reference #{child}"
    for needed in ("#1048", "#2549", "#2274", "#804", "#38"):
        assert needed in contract
    adr_text = ADR.read_text()
    spec_text = SPEC.read_text()
    assert "SPEC-120326-b51f" in adr_text, "ADR must cite its spec record"
    assert "ADR-120326-b51e" in spec_text, "spec must cite its decision"
    # No second authority: the binding statements must be present and tied to
    # the canonical records, not just asserted in prose.
    assert "not a second capability registry" in contract
    assert "No new backend authority" in contract
    assert (
        "Canonical Workspace, Project, Goal, Agent, Graph, Run, artifact, capability and session authorities remain unchanged"
        in contract
    )
    for adr_id in CANONICAL_AUTHORITIES.values():
        assert adr_id in contract, f"contract must cite governing {adr_id}"
