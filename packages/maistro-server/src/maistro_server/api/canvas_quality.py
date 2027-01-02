"""Canvas DAG read, visual evaluation, and hill-climb status (H-48).

The DAG description names stages and edges. It does not pin a model catalog.
Evaluation runs only through an injected governed egress and a canonical Run
the caller can see. A missing egress, Run, or model is unavailable, never a
score. Hill-climb status reports recorded passes; an empty history leaves the
best score absent.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.observability.correlation import bind_run_scoped
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal
from maistro_server.api.runs import get_run_store
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

router = APIRouter(prefix="/canvas", tags=["canvas-quality"])

__all__ = [
    "GovernedCanvasEgress",
    "configure_canvas_quality_door",
    "evaluate_canvas_visual",
    "get_canvas_dag",
    "get_canvas_hill_climb_status",
    "router",
]

CANVAS_DAG: dict[str, Any] = {
    "id": "canvas_davinci",
    "name": "Canvas visual pipeline",
    "description": "Style, composition, generation, critique, and refinement stages",
    "nodes": [
        {"id": "style_interpreter", "role": "art_director", "optimizable": ["prompt"]},
        {"id": "composition_planner", "role": "compositor", "optimizable": ["prompt"]},
        {"id": "generator", "role": "generator", "optimizable": ["prompt"]},
        {"id": "compositor", "role": "compositor", "optimizable": ["prompt"]},
        {"id": "critic", "role": "critic", "optimizable": ["prompt"]},
        {"id": "refiner", "role": "refiner", "optimizable": ["prompt"]},
    ],
    "edges": [
        {"from_node": "style_interpreter", "to_node": "composition_planner"},
        {"from_node": "style_interpreter", "to_node": "generator"},
        {"from_node": "composition_planner", "to_node": "generator"},
        {"from_node": "generator", "to_node": "compositor"},
        {"from_node": "compositor", "to_node": "critic"},
        {"from_node": "compositor", "to_node": "refiner"},
        {"from_node": "critic", "to_node": "refiner"},
    ],
    "evals": ["visual_quality"],
}

_EGRESS: Any = None
_HISTORY: list[dict[str, Any]] = []


class CanvasEvalBody(BaseModel):
    """One visual evaluation request bound to a canonical Run."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=3000)
    run_id: str = Field(min_length=1, max_length=128)
    model: str = Field(min_length=1, max_length=128)


class GovernedCanvasEgress:
    """Adapt the server's governed model egress to one visual evaluation."""

    def __init__(
        self,
        egress: Any,
        select_binding: Callable[[str, str], Awaitable[Any]],
    ) -> None:
        self._egress = egress
        self._select_binding = select_binding

    async def complete(self, *, context: dict[str, str], request: dict[str, Any]) -> dict[str, Any]:
        from maistro.capabilities.providers.llm_gateway import ModelChatRequest

        binding = await self._select_binding(context["workspace_id"], context["project_id"])
        result = await self._egress.complete(
            binding=binding,
            run_id=context["run_id"],
            effect_key=f"canvas-eval:{uuid.uuid4().hex}",
            request=ModelChatRequest(
                model=str(request.get("model") or ""),
                messages=list(request.get("messages") or []),
                temperature=request.get("temperature"),
                response_format=request.get("response_format"),
            ),
            actor_id=context.get("actor_id", ""),
        )
        return {"body": result.body}


def configure_canvas_quality_door(
    *,
    egress: Any = None,
    history: list[dict[str, Any]] | None = None,
) -> None:
    """Bind the governed egress and any recorded hill-climb history."""
    global _EGRESS, _HISTORY
    _EGRESS = egress
    _HISTORY = list(history or [])


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None or not auth.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _parse_score(result: Any) -> dict[str, Any]:
    body = result.get("body") if isinstance(result, dict) else getattr(result, "body", None)
    if not isinstance(body, dict):
        raise ValueError("visual quality provider returned no response body")
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("visual quality provider returned no message content") from exc
    if not isinstance(content, str):
        raise ValueError("visual quality provider returned non-text message content")
    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError("visual quality response must include an integer score from 0 to 100")
    score = parsed.get("score")
    if type(score) is not int or score < 0 or score > 100:
        raise ValueError("visual quality response must include an integer score from 0 to 100")
    return parsed


@router.get("/dag")
async def get_canvas_dag(auth: RequireAuth) -> dict[str, Any]:
    """Return the Canvas pipeline stages and edges."""
    _require_principal(auth)
    return dict(CANVAS_DAG)


@router.post("/eval")
async def evaluate_canvas_visual(body: CanvasEvalBody, auth: RequireAuth) -> dict[str, Any]:
    """Score one description through the governed egress of a visible Run."""
    principal = _require_principal(auth)
    if _EGRESS is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="visual quality evaluation is unavailable",
        )
    try:
        store = get_run_store()
    except HTTPException as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="visual quality evaluation is unavailable",
        ) from exc
    try:
        run = await store.get_run(body.run_id, principal_id=principal.user_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found") from exc
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    await require_workspace_membership(get_workspace_store(), run.workspace_id, user_id(principal))
    try:
        with bind_run_scoped(
            run_id=run.run_id,
            workspace_id=run.workspace_id,
            project_id=run.project_id,
            actor_id=principal.user_id,
        ):
            result = await _EGRESS.complete(
                context={
                    "run_id": run.run_id,
                    "workspace_id": run.workspace_id,
                    "project_id": run.project_id,
                    "actor_id": principal.user_id,
                },
                request={
                    "model": body.model,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "Score this image description from 0 to 100 and reply with JSON "
                                'only: {"score": int, "rationale": str}'
                            ),
                        },
                        {"role": "user", "content": body.description},
                    ],
                    "temperature": 0.0,
                    "response_format": {"type": "json_object"},
                },
            )
        return _parse_score(result)
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="visual quality provider returned an invalid evaluation",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="visual quality evaluation is unavailable",
        ) from exc


@router.get("/hill-climb/status")
async def get_canvas_hill_climb_status(auth: RequireAuth) -> dict[str, Any]:
    """Report recorded hill-climb passes. An empty history has no best score."""
    _require_principal(auth)
    if not _HISTORY:
        return {"state": "no_data", "passes": 0, "history": []}
    scores = [row["score"] for row in _HISTORY if isinstance(row.get("score"), int)]
    payload: dict[str, Any] = {
        "state": "ok",
        "passes": len(_HISTORY),
        "history": _HISTORY[-10:],
    }
    if scores:
        payload["best_score"] = max(scores)
    return payload
