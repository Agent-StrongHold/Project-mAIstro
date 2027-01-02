"""Product proof has to name the API, UI, and CLI or TUI surface it drove.

A capability with a shipped surface and no proof on that surface fails.
Workshop UI is a required surface once the package exists. Until then the
ledger records the surface as not shipped, and the gate stays closed on
every surface that does ship.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-product-surface-proof.py"


@pytest.fixture(scope="module")
def proof():
    spec = importlib.util.spec_from_file_location("check_product_surface_proof", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.ac("SPEC-123026-2ed6/AC-7")
def test_cli_command_without_a_test_reference_fails(proof) -> None:
    ledger = {
        "surfaces": [
            {
                "id": "cli.approvals",
                "kind": "cli",
                "shipped": True,
                "evidence": [],
            }
        ]
    }
    problems = proof.unproven(ledger)
    assert problems == ["cli.approvals has no API, UI, or CLI proof"]


def test_cli_command_with_a_test_reference_passes(proof) -> None:
    ledger = {
        "surfaces": [
            {
                "id": "cli.approvals",
                "kind": "cli",
                "shipped": True,
                "evidence": ["packages/maistro-core/tests/test_cli.py"],
            }
        ]
    }
    assert proof.unproven(ledger) == []


@pytest.mark.ac("SPEC-123026-2ed6/AC-8")
def test_unshipped_workshop_ui_is_recorded_and_does_not_invent_a_pass(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    workshop = next(item for item in ledger["surfaces"] if item["id"] == "ui.workshop")
    assert workshop["shipped"] is False
    assert workshop["evidence"] == []
    assert "ui.workshop" not in " ".join(proof.unproven(ledger))


@pytest.mark.ac("SPEC-123026-2ed6/AC-24")
def test_placeholder_launch_tui_is_recorded_and_does_not_invent_a_pass(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    launch = next(item for item in ledger["surfaces"] if item["id"] == "tui.launch")
    assert launch["shipped"] is False
    assert "tui.launch" not in " ".join(proof.unproven(ledger))


def test_shipped_cli_surfaces_are_discovered_from_the_command_table(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    ids = {item["id"] for item in ledger["surfaces"]}
    assert "cli.install" in ids
    assert "cli.approvals" in ids
    assert "cli.builders" in ids
    assert "tui.builders" in ids


def test_nested_campaign_and_canvas_routes_count_split_path_tests(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    problems = proof.unproven(ledger)
    assert not any("campaigns" in item and "controls" in item for item in problems)
    assert not any("/designs/" in item and "/exports" in item for item in problems)
    assert not any("/invites/" in item for item in problems)


def test_api_surface_ids_keep_the_http_method(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    api_ids = [item["id"] for item in ledger["surfaces"] if item["kind"] == "api"]
    assert api_ids
    methods = {"GET", "POST", "PUT", "PATCH", "DELETE", "WEBSOCKET"}
    assert all(item.split(":", 1)[1].split(" ", 1)[0] in methods for item in api_ids)
    workspace = [item for item in api_ids if item.endswith("/{workspace_id}")]
    methods = {item.split(":", 1)[1].split(" ", 1)[0] for item in workspace}
    assert {"GET", "PATCH", "DELETE"} <= methods


def test_incidental_route_text_is_not_evidence(proof, tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_incidental.py").write_text(
        "# GET /workspaces/{workspace_id}/campaigns/{campaign_id}/controls\n"
        "def test_health(client):\n"
        '    client.get("/health")\n'
        '    assert "approvals" in "see the approvals command"\n'
    )
    route = "/workspaces/{workspace_id}/campaigns/{campaign_id}/controls"
    assert proof._evidence_for(route, [tmp_path], kind="api", method="GET") == []
    assert proof._evidence_for("approvals", [tmp_path], kind="cli") == []


def test_client_call_with_split_path_is_method_specific_evidence(proof, tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_controls.py").write_text(
        "def test_controls(client):\n"
        '    base = f"/workspaces/{workspace_id}/campaigns/{campaign_id}"\n'
        '    client.post(f"{base}/controls")\n'
    )
    route = "/workspaces/{workspace_id}/campaigns/{campaign_id}/controls"
    assert proof._evidence_for(route, [tmp_path], kind="api", method="POST")
    assert proof._evidence_for(route, [tmp_path], kind="api", method="GET") == []


def test_cli_invoke_argv_is_evidence_and_help_text_is_not(proof, tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_cli_drive.py").write_text(
        "def test_approvals(runner, app):\n"
        '    result = runner.invoke(app, ["approvals", "list"])\n'
        "    assert result.exit_code == 0\n"
    )
    (tests / "test_cli_mention.py").write_text(
        "def test_help(runner, app):\n"
        '    result = runner.invoke(app, ["--help"])\n'
        '    assert "approvals" in result.output\n'
    )
    hits = proof._evidence_for("approvals", [tmp_path], kind="cli")
    assert hits == ["tests/test_cli_drive.py"]


def test_helper_call_and_composed_base_are_invocations(proof, tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_helpers.py").write_text(
        "class Api:\n"
        "    @property\n"
        "    def base(self) -> str:\n"
        '        return f"/workspaces/{self.ws}/hooks"\n'
        "    async def call(self, method, path):\n"
        '        return await self.http.request(method, "/delegated-agents" + path)\n'
        "async def test_drive(api):\n"
        '    await api.call("POST", "/persistent")\n'
        '    hook = f"{api.base}/canvas.export"\n'
        "    await api.client.get(hook)\n"
        '    await api.client.post(f"{hook}/trigger")\n'
    )
    assert proof._evidence_for(
        "/delegated-agents/persistent", [tmp_path], kind="api", method="POST"
    )
    assert proof._evidence_for(
        "/workspaces/{workspace_id}/hooks/{hook_name}", [tmp_path], kind="api", method="GET"
    )
    assert proof._evidence_for(
        "/workspaces/{workspace_id}/hooks/{hook_name}/trigger",
        [tmp_path],
        kind="api",
        method="POST",
    )


@pytest.mark.ac("SPEC-123026-2ed6/AC-7")
def test_incidental_canvas_test_file_is_not_ui_evidence(proof, tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "generationRoutes.test.js").write_text(
        'describe("canvas api", () => {\n'
        '  it("mentions Canvas Studio", () => {\n'
        '    expect("Canvas Studio").toBeTruthy();\n'
        "  });\n"
        "});\n"
    )
    assert proof._ui_evidence([tmp_path]) == []


@pytest.mark.ac("SPEC-123026-2ed6/AC-7")
def test_canvas_ui_driver_call_is_ui_evidence(proof, tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_canvas_ui.py").write_text(
        "def test_open(live):\n"
        '    result = live.drive_canvas_ui("http://127.0.0.1:4173")\n'
        '    assert result["outcome"] == "driven"\n'
    )
    hits = proof._ui_evidence([tmp_path])
    assert hits == ["tests/test_canvas_ui.py"]


@pytest.mark.ac("SPEC-123026-2ed6/AC-7")
def test_shipped_canvas_ui_has_invocation_shaped_evidence(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    canvas = next(item for item in ledger["surfaces"] if item["id"] == "ui.canvas")
    assert canvas["shipped"] is True
    assert canvas["evidence"]
    assert "generationRoutes.test.js" not in " ".join(canvas["evidence"])
    assert "ui.canvas" not in " ".join(proof.unproven(ledger))
