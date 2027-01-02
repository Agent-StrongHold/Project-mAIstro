"""The separate wave executor is gone; planning still feeds canonical graphs (#3384)."""

from __future__ import annotations

import ast
from dataclasses import fields
from pathlib import Path

import pytest

from maistro.graph.nodes.agent_synth_dag import AgentSynthDagNode
from maistro.orchestrator.master import MasterOrchestrator
from maistro.orchestrator.planner import SuperPlanner
from maistro.orchestrator.waves.fan_out import validate_fan_out_width
from maistro.orchestrator.waves.types import WaveHandle, WaveSpec

_CORE = Path(__file__).resolve().parents[3] / "src" / "maistro"


def test_wave_handle_carries_no_execution_status() -> None:
    names = {field.name for field in fields(WaveHandle)}
    assert "status" not in names
    handle = WaveHandle(wave_id="w1", branch="w1", head_sha=None, succeeded=False)
    assert handle.succeeded is False


def test_super_planner_does_not_execute_waves() -> None:
    planner = SuperPlanner()
    assert not hasattr(planner, "execute_ensemble")
    assert not hasattr(planner, "build_wave_orchestrator")


def test_wave_executor_module_defines_no_orchestrator() -> None:
    source = (_CORE / "orchestrator" / "waves" / "ensemble.py").read_text()
    tree = ast.parse(source)
    defined = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert "WaveOrchestrator" not in defined
    assert "WaveEnsembleStrategy" not in defined


def test_fan_out_width_still_bounds_synth_dag_planning() -> None:
    specs = tuple(
        WaveSpec(wave_id=f"n{i}", agent_recipe="transform.format_markdown", inputs={})
        for i in range(2)
    )
    validate_fan_out_width(specs, max_parallel=2)
    with pytest.raises(ValueError, match="exceeding max_parallel"):
        validate_fan_out_width(specs, max_parallel=1)
    assert AgentSynthDagNode is not None


def test_planner_waves_still_load_onto_the_canonical_master() -> None:
    planner = SuperPlanner()
    waves = planner.plan()
    orchestrator = MasterOrchestrator()
    orchestrator.load_plan(waves)
    assert waves
