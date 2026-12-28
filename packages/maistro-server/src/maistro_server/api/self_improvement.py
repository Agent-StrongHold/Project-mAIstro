"""Workspace self-improvement flag and Run evaluation API (ADR-122826-b452, #2886).

Members read the flag and recorded evaluations, owners change the flag, and
contributors or owners trigger an evaluation. The domain behavior lives in
``maistro.workspaces.self_improvement`` and ``maistro.runs.self_improvement``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, StrictBool

from maistro.capabilities.governed_invocation import InvocationApprovalRequired, InvocationDenied
from maistro.capabilities.invocation import (
    CapabilityUnavailable,
    EffectNotApplied,
    UnsafeEffectRetry,
)
from maistro.credentials.router import CredentialScopeError
from maistro.quota.invocation_quota import InvocationQuotaDenied
from maistro.runs.scoped_reads import RunNotVisible, ScopedRunReader
from maistro.runs.self_improvement import (
    EvaluationAttemptsExhausted,
    EvaluationRunNotFinished,
    EvaluationRunNotFound,
    EvaluatorUnavailable,
    MalformedEvaluation,
    RunEvaluation,
    RunEvaluator,
)
from maistro.workspaces import WorkspaceStore
from maistro.workspaces.self_improvement import SelfImprovementFlag
from maistro_server.api.auth import RequireAuth
from maistro_server.api.workspace_access import (
    authorized,
    get_workspace_store,
    require_workspace_membership,
    require_workspace_owner,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}", tags=["self-improvement"])

_evaluator: RunEvaluator | None = None
_run_reader: ScopedRunReader | None = None

_EVALUATION_ERRORS: tuple[tuple[type[Exception], int, str], ...] = (
    (EvaluationRunNotFound, status.HTTP_404_NOT_FOUND, "Run not found"),
    (EvaluationRunNotFinished, status.HTTP_409_CONFLICT, "Run has not finished"),
    (
        EvaluationAttemptsExhausted,
        status.HTTP_409_CONFLICT,
        "Evaluation attempts for this Run are exhausted",
    ),
    (UnsafeEffectRetry, status.HTTP_409_CONFLICT, "Evaluation outcome is unresolved"),
    (InvocationDenied, status.HTTP_403_FORBIDDEN, "Evaluation was denied by policy"),
    (InvocationApprovalRequired, status.HTTP_403_FORBIDDEN, "Evaluation requires approval"),
    (InvocationQuotaDenied, status.HTTP_429_TOO_MANY_REQUESTS, "Evaluation quota exhausted"),
    (EvaluatorUnavailable, status.HTTP_503_SERVICE_UNAVAILABLE, "Evaluator is not configured"),
    (CapabilityUnavailable, status.HTTP_503_SERVICE_UNAVAILABLE, "Evaluator model unavailable"),
    (CredentialScopeError, status.HTTP_503_SERVICE_UNAVAILABLE, "Evaluator credential missing"),
    (MalformedEvaluation, status.HTTP_502_BAD_GATEWAY, "Evaluator returned malformed output"),
    (EffectNotApplied, status.HTTP_502_BAD_GATEWAY, "Evaluator model call failed"),
)
_MAPPED_ERRORS = tuple(error for error, _, _ in _EVALUATION_ERRORS)


def configure_self_improvement(
    evaluator: RunEvaluator | None, run_reader: ScopedRunReader | None = None
) -> None:
    """Bind the process's evaluator and Run reader; ``None`` takes the routes offline."""
    global _evaluator, _run_reader
    _evaluator = evaluator
    _run_reader = run_reader


def get_run_evaluator() -> RunEvaluator:
    if _evaluator is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No self-improvement evaluator is configured",
        )
    return _evaluator


def get_run_reader() -> ScopedRunReader:
    if _run_reader is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No Run reader is configured",
        )
    return _run_reader


WorkspaceStoreDep = Annotated[WorkspaceStore, Depends(get_workspace_store)]
EvaluatorDep = Annotated[RunEvaluator, Depends(get_run_evaluator)]
RunReaderDep = Annotated[ScopedRunReader, Depends(get_run_reader)]


class SetSelfImprovementBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool


def _evaluation_error(exc: Exception) -> HTTPException:
    code, detail = next((c, d) for error, c, d in _EVALUATION_ERRORS if isinstance(exc, error))
    return HTTPException(status_code=code, detail=detail)


async def _require_run(
    reader: ScopedRunReader, workspace_id: str, run_id: str, principal_id: str
) -> None:
    try:
        run = await reader.get_run(run_id, principal_id=principal_id)
    except RunNotVisible as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from exc
    if run.workspace_id != workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")


@router.get("/self-improvement", response_model=SelfImprovementFlag)
async def get_self_improvement(
    workspace_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    evaluator: EvaluatorDep,
) -> SelfImprovementFlag:
    """Read the Workspace's self-improvement flag, for any member."""
    await require_workspace_membership(workspace_store, workspace_id, user_id(auth))
    return await evaluator.settings.read(workspace_id)


@router.put("/self-improvement", response_model=SelfImprovementFlag)
async def set_self_improvement(
    workspace_id: str,
    body: SetSelfImprovementBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    evaluator: EvaluatorDep,
) -> SelfImprovementFlag:
    """Turn the Workspace's self-improvement flag on or off. Owner only."""
    requester = user_id(auth)
    await require_workspace_owner(workspace_store, workspace_id, requester)
    return await authorized(
        evaluator.settings.set_enabled(workspace_id, enabled=body.enabled, principal_id=requester)
    )


@router.post("/runs/{run_id}/evaluation", response_model=RunEvaluation)
async def evaluate_run(
    workspace_id: str,
    run_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    evaluator: EvaluatorDep,
    reader: RunReaderDep,
) -> RunEvaluation:
    """Evaluate a finished Run. Contributor or owner; repeats return the same evaluation."""
    requester = user_id(auth)
    membership = await require_workspace_membership(workspace_store, workspace_id, requester)
    if not membership.can_contribute:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace contributor permission required",
        )
    await _require_run(reader, workspace_id, run_id, requester)
    try:
        evaluation = await evaluator.evaluate(
            workspace_id=workspace_id, run_id=run_id, actor_id=requester
        )
    except _MAPPED_ERRORS as exc:
        raise _evaluation_error(exc) from exc
    if evaluation is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Self-improvement is off for this Workspace",
        )
    return evaluation


@router.get("/runs/{run_id}/evaluation", response_model=RunEvaluation)
async def get_run_evaluation(
    workspace_id: str,
    run_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    evaluator: EvaluatorDep,
    reader: RunReaderDep,
) -> RunEvaluation:
    """Read the recorded evaluation of a Run, for any member."""
    requester = user_id(auth)
    await require_workspace_membership(workspace_store, workspace_id, requester)
    await _require_run(reader, workspace_id, run_id, requester)
    try:
        evaluation = await evaluator.get(workspace_id=workspace_id, run_id=run_id)
    except EvaluationRunNotFound as exc:
        raise _evaluation_error(exc) from exc
    if evaluation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation not found")
    return evaluation


# FastAPI registers these handlers from their decorators, which static import
# scanning cannot see; naming them here keeps them out of the Vulture ledger.
__all__ = [
    "SetSelfImprovementBody",
    "configure_self_improvement",
    "evaluate_run",
    "get_run_evaluation",
    "get_run_evaluator",
    "get_run_reader",
    "get_self_improvement",
    "router",
    "set_self_improvement",
]
