"""Live product proof drives shipped CLI and API surfaces on a running process."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "run-live-product-proof.py"


@pytest.fixture(scope="module")
def live():
    spec = importlib.util.spec_from_file_location("run_live_product_proof", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_path_parameters_are_filled_with_a_proof_token(live) -> None:
    assert live.fill_path("/v1/workspaces/{workspace_id}/agents/{agent_id}") == (
        "/v1/workspaces/proof/agents/proof"
    )


def test_http_404_is_a_missing_live_surface(live) -> None:
    assert live.classify_http(404, b'{"detail":"Not Found"}') == "missing"


def test_resource_404_still_counts_as_a_driven_surface(live) -> None:
    body = b'{"error":{"type":"http_error","message":"Task not found"}}'
    assert live.classify_http(404, body) == "driven"


def test_http_422_still_counts_as_a_driven_surface(live) -> None:
    assert live.classify_http(422, b"{}") == "driven"


def test_http_500_is_recorded_as_degraded_not_missing(live) -> None:
    assert live.classify_http(500, b"{}") == "degraded"


def test_cli_drive_covers_every_shipped_command(live) -> None:
    commands = live.cli_commands()
    assert commands
    driven = {live.cli_argv(command)[0] for command in commands}
    assert driven == set(commands)


def test_safe_cli_commands_run_a_real_subcommand(live) -> None:
    assert live.cli_argv("sandbox") == ["sandbox", "status"]
    assert live.cli_argv("launch") == ["launch", "tui"]
    assert live.cli_argv("portability") == ["portability", "formats"]
    assert live.cli_argv("conformance") == ["conformance", "subjects"]


def test_missing_live_surfaces_fail_the_run(live) -> None:
    report = {
        "cli": [{"id": "cli.sandbox", "outcome": "driven"}],
        "api": [{"id": "api.server:GET /health", "outcome": "missing"}],
        "ui": [{"id": "ui.workshop", "outcome": "unshipped"}],
    }
    failures = live.live_failures(report)
    assert failures == ["api.server:GET /health"]
