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
from maistro.builders.graph_executor import (
    CanonicalGraphPipelineExecutor,
    DispatchResult,
    PipelineDispatcher,
)
from maistro.builders.interactive import (
    BuildersExecutionSpine,
    CanonicalInteractiveTurnExecutor,
    InteractiveTurnResult,
)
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
from maistro.builders.verifier import InvariantVerifier

__all__ = [
    "ATTEMPT_RETRO_EVIDENCE_KEY",
    "BUILDER_PIPELINE",
    "DEFAULT_RETRO_MAX_CHARS",
    "MUTATING_TOOLS",
    "READ_ONLY_TOOLS",
    "SECONDARY_VERIFY_LANES",
    "VERIFICATION_REPORT_EVIDENCE_KEY",
    "ArtifactRef",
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
    "InteractiveTurnResult",
    "InvariantVerifier",
    "IssueUpdate",
    "LearningEvent",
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
