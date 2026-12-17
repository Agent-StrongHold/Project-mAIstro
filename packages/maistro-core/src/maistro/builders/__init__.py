"""Builders 2.0 workflow runtime package."""

from __future__ import annotations

import importlib
from typing import Any

from maistro.builders.contracts import (
    ArtifactRef,
    RunRequest,
    RunResult,
    RunStatus,
    WorkerName,
    WorkerStatus,
)
from maistro.builders.graph import PipelineGraph, PipelineNode, RunContext
from maistro.builders.logger import BuilderAction, BuildersLogger, LearningEvent
from maistro.builders.orchestrator import BuildersOrchestrator, RunState
from maistro.builders.retro import (
    ATTEMPT_RETRO_EVIDENCE_KEY,
    DEFAULT_RETRO_MAX_CHARS,
    AttemptRetro,
    dedupe_retros,
    mine_attempt_retro,
    parse_attempt_retro,
    render_prior_attempts_context,
    retro_telemetry_counts,
)
from maistro.builders.runtime import BuildersRuntime
from maistro.builders.services import (
    InMemoryArtifactStore,
    InMemoryEventBus,
    InMemoryGitHubService,
    InMemoryWorkspaceService,
    IssueUpdate,
    PullRequestRef,
    WorkspaceRef,
)
from maistro.builders.spec_coverage import check_spec_coverage
from maistro.builders.spec_templates import SpecTemplateStore
from maistro.builders.verifier import (
    MUTATING_TOOLS,
    READ_ONLY_TOOLS,
    SECONDARY_VERIFY_LANES,
    VERIFICATION_REPORT_EVIDENCE_KEY,
    IndependentVerifier,
    InvariantVerifier,
    ParsedVerdict,
    PermissionIntersector,
    ReadOnlyVerificationGate,
    SecondaryLaneResult,
    SecondaryVerifyLane,
    SecondaryVerifyLaneRegistry,
    VerificationParseError,
    VerificationPermissionError,
    VerificationReport,
    VerificationRunner,
    VerificationVerdict,
    WorktreePathEscapeError,
    compute_tree_digest,
    derive_acceptance_criteria,
    intersect_read_only_permissions,
    parse_verification_result,
    read_only_permission_table,
)

#: Canonical graph/pipeline/interactive execution seams load lazily via PEP 562
#: (matching ``maistro.personas`` #552): the RSI promotion path imports the
#: Builders sandbox and loop submodules, so the package initializer keeps its
#: static import graph free of ``maistro.container`` and ``maistro.codebase``.
_LAZY_EXPORTS: dict[str, str] = {
    "BUILDER_PIPELINE": "maistro.builders.pipeline",
    "BuilderPipeline": "maistro.builders.pipeline",
    "PipelineRun": "maistro.builders.pipeline",
    "PipelineStage": "maistro.builders.pipeline",
    "RuntimeDispatcher": "maistro.builders.pipeline",
    "StageStatus": "maistro.builders.pipeline",
    "BuildersDAG": "maistro.builders.dag",
    "BuildersDagFailure": "maistro.builders.dag",
    "BuildersDagResult": "maistro.builders.dag",
    "DagRun": "maistro.builders.dag",
    "Gate": "maistro.builders.dag",
    "StageResult": "maistro.builders.dag",
    "StageSpec": "maistro.builders.dag",
    "builders_dag_to_graph": "maistro.builders.dag",
    "coverage_gate": "maistro.builders.dag",
    "default_builders_dag": "maistro.builders.dag",
    "review_gate": "maistro.builders.dag",
    "run_builders_dag": "maistro.builders.dag",
    "to_pipeline_graph": "maistro.builders.dag",
    "verdict_gate": "maistro.builders.dag",
    "CanonicalGraphPipelineExecutor": "maistro.builders.graph_executor",
    "DispatchResult": "maistro.builders.graph_executor",
    "PipelineDispatcher": "maistro.builders.graph_executor",
    "BuildersExecutionSpine": "maistro.builders.interactive",
    "CanonicalInteractiveTurnExecutor": "maistro.builders.interactive",
    "InteractiveTurnResult": "maistro.builders.interactive",
}


def __getattr__(name: str) -> Any:
    """Resolve lazy execution-seam re-exports on first attribute access."""
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is not None:
        module = importlib.import_module(module_name)
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ATTEMPT_RETRO_EVIDENCE_KEY",
    "BUILDER_PIPELINE",
    "DEFAULT_RETRO_MAX_CHARS",
    "MUTATING_TOOLS",
    "READ_ONLY_TOOLS",
    "SECONDARY_VERIFY_LANES",
    "VERIFICATION_REPORT_EVIDENCE_KEY",
    "ArtifactRef",
    "AttemptRetro",
    "BuilderAction",
    "BuilderPipeline",
    "BuildersDAG",
    "BuildersDagFailure",
    "BuildersDagResult",
    "BuildersExecutionSpine",
    "BuildersLogger",
    "BuildersOrchestrator",
    "BuildersRuntime",
    "CanonicalGraphPipelineExecutor",
    "CanonicalInteractiveTurnExecutor",
    "DagRun",
    "DispatchResult",
    "Gate",
    "InMemoryArtifactStore",
    "InMemoryEventBus",
    "InMemoryGitHubService",
    "InMemoryWorkspaceService",
    "IndependentVerifier",
    "InteractiveTurnResult",
    "InvariantVerifier",
    "IssueUpdate",
    "LearningEvent",
    "ParsedVerdict",
    "PermissionIntersector",
    "PipelineDispatcher",
    "PipelineGraph",
    "PipelineNode",
    "PipelineRun",
    "PipelineStage",
    "PullRequestRef",
    "ReadOnlyVerificationGate",
    "RunContext",
    "RunRequest",
    "RunResult",
    "RunState",
    "RunStatus",
    "RuntimeDispatcher",
    "SecondaryLaneResult",
    "SecondaryVerifyLane",
    "SecondaryVerifyLaneRegistry",
    "SpecTemplateStore",
    "StageResult",
    "StageSpec",
    "StageStatus",
    "VerificationParseError",
    "VerificationPermissionError",
    "VerificationReport",
    "VerificationRunner",
    "VerificationVerdict",
    "WorkerName",
    "WorkerStatus",
    "WorkspaceRef",
    "WorktreePathEscapeError",
    "builders_dag_to_graph",
    "check_spec_coverage",
    "compute_tree_digest",
    "coverage_gate",
    "dedupe_retros",
    "default_builders_dag",
    "derive_acceptance_criteria",
    "intersect_read_only_permissions",
    "mine_attempt_retro",
    "parse_attempt_retro",
    "parse_verification_result",
    "read_only_permission_table",
    "render_prior_attempts_context",
    "retro_telemetry_counts",
    "review_gate",
    "run_builders_dag",
    "to_pipeline_graph",
    "verdict_gate",
]
