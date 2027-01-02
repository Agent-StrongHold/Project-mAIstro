"""SDK authoring docs match the production surfaces they teach (#3036).

Slice ``sdk-authoring-docs-adr-closeout`` of epic #942: the M9-E authoring
page (``docs/extensions/sdk-authoring.md``) and the connector SDK decision
record (``ADR-100526-be49``) are now the author-facing documentation for the
three SDKs. These tests pin them to reality so they cannot drift:

* the ADR is Accepted — front matter, promotion history, and the derived
  ADR-INDEX row agree;
* every ``from maistro.<sdk> import (...)`` statement in the authoring page
  names a symbol the real SDK module actually exports (docs teach only
  importable production surface);
* every ``maistro ...`` command in the page resolves to a registered CLI
  command, and every ``uv run pytest`` path names a wired test flow that
  exists in the tree.

A renamed SDK symbol, a moved test path, or a removed CLI command fails
these loudly — the docs cannot promise a flow that no longer exists.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "extensions" / "sdk-authoring.md"
GUIDE = ROOT / "docs" / "extensions" / "authoring-guide.md"
README = ROOT / "docs" / "extensions" / "README.md"
ADR = ROOT / "docs" / "adr" / "ADR-100526-be49-connector-source-sdk.md"
INDEX = ROOT / "docs" / "adr" / "ADR-INDEX.md"

ADR_ID = "ADR-100526-be49"

# ---------------------------------------------------------------------------
# Code-fence extraction shared by the surface pins
# ---------------------------------------------------------------------------


def _fenced_blocks(text: str) -> list[str]:
    """Return every ```-fenced block body, in document order."""
    return re.findall(r"```[a-z]*\n(.*?)```", text, re.DOTALL)


def _page_text() -> str:
    assert PAGE.is_file(), f"authoring page missing: {PAGE}"
    return PAGE.read_text()


def _imported_names(block: str, module: str) -> list[str]:
    """Names imported from ``module`` inside one fenced python block."""
    names: list[str] = []
    for match in re.finditer(
        r"from\s+" + re.escape(module) + r"\s+import\s+\((.*?)\)", block, re.DOTALL
    ):
        names.extend(
            name.strip().rstrip(",") for name in match.group(1).split("\n") if name.strip()
        )
    return [name for name in names if name and not name.startswith("#")]


# ---------------------------------------------------------------------------
# ADR-100526-be49 is Accepted, consistently everywhere
# ---------------------------------------------------------------------------


def _front_matter(text: str) -> str:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "ADR front matter missing"
    return match.group(1)


def test_connector_sdk_adr_front_matter_is_accepted() -> None:
    front = _front_matter(ADR.read_text())
    assert re.search(r"^status: Accepted$", front, re.MULTILINE)
    accepted = re.search(r"^accepted: (\d{4}-\d{2}-\d{2})$", front, re.MULTILINE)
    assert accepted, "Accepted ADR must record its accepted date"


def test_connector_sdk_adr_history_records_the_promotion() -> None:
    front = _front_matter(ADR.read_text())
    history = re.search(r"^history:\n((?:  - status:.*\n(?:    .*\n)*)+)", front, re.MULTILINE)
    assert history, "history block missing"
    statuses = re.findall(r"  - status: (\w+)", history.group(1))
    assert statuses[0] == "Proposed", "promotion history must start at Proposed"
    assert statuses[-1] == "Accepted", f"history must end Accepted, got {statuses}"


def test_adr_index_row_agrees_with_the_accepted_adr() -> None:
    row = next(line for line in INDEX.read_text().splitlines() if line.startswith(f"| {ADR_ID} "))
    cells = [cell.strip() for cell in row.split("|")]
    # cells[0] is empty (leading pipe); then id, ver, status, created, accepted.
    assert cells[1] == ADR_ID
    assert cells[3] == "Accepted", f"index status for {ADR_ID} must be Accepted"
    assert cells[5] != "—", "Accepted ADR must carry an accepted date in the index"


def test_connector_sdk_adr_records_implementation_evidence() -> None:
    text = ADR.read_text()
    assert "## Compliance" in text, "acceptance requires recorded implementation evidence"
    for evidence in (
        "maistro.connectors",
        "run_connector_conformance",
        "test_m9e_family_install.py",
        "docs/extensions/sdk-authoring.md",
    ):
        assert evidence in text, f"compliance evidence missing: {evidence}"


# ---------------------------------------------------------------------------
# The authoring page teaches only real, importable SDK surface
# ---------------------------------------------------------------------------

SDK_MODULES = {
    "maistro.capabilities.provider_adapters": "provider_adapters",
    "maistro.connectors": "connectors",
    "maistro.extensions.tool_skill": "tool_skill",
}


@pytest.mark.parametrize("module", sorted(SDK_MODULES))
def test_every_documented_sdk_import_is_real(module: str) -> None:
    import importlib

    sdk = importlib.import_module(module)
    exported = set(getattr(sdk, "__all__", ()))
    documented: set[str] = set()
    for block in _fenced_blocks(_page_text()):
        documented.update(_imported_names(block, module))
    assert documented, f"authoring page documents no imports from {module}"
    unknown = sorted(documented - exported)
    assert not unknown, f"authoring page imports names {module} does not export: {unknown}"


def test_page_covers_all_three_sdk_families() -> None:
    text = _page_text()
    for module in (
        "maistro.capabilities.provider_adapters",
        "maistro.connectors",
        "maistro.extensions.tool_skill",
    ):
        assert f"from {module} import" in text, f"family walkthrough missing: {module}"
    for section in ("Provider adapters", "Connector sources", "Tools and Skills"):
        assert "## " in text and section in text, f"family section missing: {section}"


# ---------------------------------------------------------------------------
# Every documented command matches a wired flow
# ---------------------------------------------------------------------------


def _cli_commands(text: str) -> list[str]:
    """``maistro <sub> <cmd>`` heads inside fenced bash blocks."""
    found: list[str] = []
    for block in _fenced_blocks(text):
        for line in block.splitlines():
            line = line.strip().rstrip("\\").strip()
            match = re.match(r"maistro\s+(\S+)\s+(\S+)", line)
            if match:
                found.append(f"{match.group(1)} {match.group(2)}")
    return found


def test_every_documented_maistro_command_is_registered() -> None:
    from maistro.cli import app as cli_app
    from maistro.cli._connectors import app as connectors_app
    from maistro.cli._extension_authoring import app as authoring_app
    from maistro.cli._extensions import app as extensions_app

    registered: dict[str, set[str]] = {
        "connectors": {cmd.name for cmd in connectors_app.registered_commands},
        "extensions": {cmd.name for cmd in extensions_app.registered_commands},
        "extension": {cmd.name for cmd in authoring_app.registered_commands},
        # sub-typer names wired on the root app:
        "__root__": {cmd.name for cmd in cli_app.registered_commands}
        | {t.name for t in cli_app.registered_groups},
    }
    documented = _cli_commands(_page_text())
    assert documented, "authoring page documents no maistro commands"
    for command in documented:
        sub, cmd = command.split(" ", 1)
        table = registered.get(sub, registered["__root__"])
        assert cmd in table, f"documented command not registered: maistro {command}"


def test_every_documented_pytest_path_is_a_wired_flow() -> None:
    text = _page_text()
    paths: set[str] = set()
    for block in _fenced_blocks(text):
        for line in block.splitlines():
            match = re.search(r"uv run pytest (\S+)", line)
            if match:
                paths.add(match.group(1))
    assert paths, "authoring page documents no pytest flows"
    for path in sorted(paths):
        assert (ROOT / path).exists(), f"documented pytest flow does not exist: {path}"


# ---------------------------------------------------------------------------
# The page is discoverable from the guides readers already have
# ---------------------------------------------------------------------------


def test_authoring_guide_and_readme_link_the_sdk_page() -> None:
    assert "sdk-authoring.md" in GUIDE.read_text(), "authoring guide must link the SDK page"
    assert "sdk-authoring.md" in README.read_text(), "extensions README must list the SDK page"


def test_page_links_the_connector_adr_and_sibling_docs() -> None:
    text = _page_text()
    for link in (
        "../adr/ADR-105-provider-adapter-sdk.md",
        "../adr/ADR-100526-be49-connector-source-sdk.md",
        "authoring-guide.md",
        "tool-skill-contracts.md",
    ):
        assert link in text, f"authoring page must link {link}"
