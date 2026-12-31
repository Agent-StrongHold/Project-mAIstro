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


def test_unshipped_workshop_ui_is_recorded_and_does_not_invent_a_pass(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    workshop = next(item for item in ledger["surfaces"] if item["id"] == "ui.workshop")
    assert workshop["shipped"] is False
    assert workshop["evidence"] == []
    assert "ui.workshop" not in " ".join(proof.unproven(ledger))


def test_shipped_cli_surfaces_are_discovered_from_the_command_table(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    ids = {item["id"] for item in ledger["surfaces"]}
    assert "cli.approvals" in ids
    assert "cli.builders" in ids
    assert "tui.builders" in ids


def test_nested_campaign_and_canvas_routes_count_split_path_tests(proof) -> None:
    ledger = proof.build_ledger(ROOT)
    problems = proof.unproven(ledger)
    assert not any("campaigns" in item and "controls" in item for item in problems)
    assert not any("/designs/" in item and "/exports" in item for item in problems)
    assert not any("/invites/" in item for item in problems)
