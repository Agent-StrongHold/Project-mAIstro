"""Design projects, skills, packs, systems, render refusal, and consistency (H-47).

Project rows are scoped to the caller's Workspace. A missing design package,
an unstarted engine, or a missing project store is 503. Render stays
unavailable until the canonical Canvas seam exists. Consistency evaluation is
read-only.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field

from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

logger = logging.getLogger("maistro_server.design")

router = APIRouter(prefix="/design", tags=["design"])

__all__ = [
    "bind_design_store",
    "configure_design_door",
    "create_design_project",
    "evaluate_design_consistency",
    "get_design_project",
    "get_design_render_job",
    "get_skill_discovery_form",
    "list_design_packs",
    "list_design_projects",
    "list_design_skills",
    "list_design_systems",
    "router",
    "start_design_project_render",
    "start_design_runtime",
]

_ENGINE: Any = None
_STORE: Any = None
_RUN_STORE: Any = None
_READY = False
_CAUSE: str | None = None


class DiscoveryBody(BaseModel):
    """Discovery answers that prepare one design project."""

    model_config = ConfigDict(extra="forbid")

    skill_slug: str = Field(min_length=1, max_length=128)
    responses: dict[str, str] = Field(default_factory=dict)
    design_system_slug: str = Field(default="default", min_length=1, max_length=128)
    trust_tier: str = "t3"


def configure_design_door(
    *,
    engine: Any = None,
    store: Any = None,
    run_store: Any = None,
    ready: bool = False,
    cause: str | None = None,
) -> None:
    """Bind the design engine, project store, and canonical Run store."""
    global _ENGINE, _STORE, _RUN_STORE, _READY, _CAUSE
    _ENGINE = engine
    _STORE = store
    _RUN_STORE = run_store
    _READY = ready
    _CAUSE = cause


def bind_design_store(store: Any) -> None:
    """Attach a project store without discarding the loaded catalogs."""
    configure_design_door(
        engine=_ENGINE,
        store=store,
        run_store=_RUN_STORE,
        ready=_READY,
        cause=_CAUSE,
    )


def start_design_runtime(run_store: Any) -> None:
    """Load the packaged design catalogs when maistro-design is installed."""
    try:
        from maistro_design.engine import DesignEngine
        from maistro_design.skills.builtins import load_builtins
        from maistro_design.skills.registry import InMemoryDesignSkillRegistry
        from maistro_design.systems.importer import load_bundled
        from maistro_design.systems.registry import InMemoryDesignSystemRegistry
    except ImportError:
        configure_design_door(
            ready=False,
            cause="maistro-design is not installed",
            run_store=run_store,
        )
        return
    try:
        skills = InMemoryDesignSkillRegistry()
        load_builtins(skills)
        systems = InMemoryDesignSystemRegistry()
        load_bundled(systems)
        engine = DesignEngine(skills, systems)
    except Exception as exc:
        logger.warning("design catalogs could not be loaded: %s", exc)
        configure_design_door(
            ready=False,
            cause="design catalogs could not be loaded",
            run_store=run_store,
        )
        return
    configure_design_door(engine=engine, store=None, run_store=run_store, ready=True)


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None or not auth.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_ready() -> None:
    if not _READY or _ENGINE is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Design service unavailable: {_CAUSE or 'cause not recorded'}",
        )


def _require_store() -> Any:
    _require_ready()
    if _STORE is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Design persistence unavailable",
        )
    return _STORE


async def _require_member(auth: Principal | None, workspace_id: str) -> str:
    principal = _require_principal(auth)
    await require_workspace_membership(get_workspace_store(), workspace_id, user_id(principal))
    return principal.user_id


def _skill_payload(skill: Any) -> dict[str, Any]:
    return {
        "slug": skill.slug,
        "name": skill.name,
        "mode": skill.mode.value,
        "description": skill.description,
        "featured": skill.featured,
        "output_formats": [fmt.value for fmt in skill.output_formats],
        "tags": skill.tags,
        "discovery_form": [field.to_dict() for field in skill.discovery_form],
        "render_slot": skill.render_slot.value if skill.render_slot else None,
    }


@router.get("/skills")
async def list_design_skills(auth: RequireAuth) -> list[dict[str, Any]]:
    """List design skills whose renderer slot is available."""
    _require_principal(auth)
    _require_ready()
    skills = _ENGINE._skills.list_all()
    return [_skill_payload(skill) for skill in skills]


@router.get("/skills/{skill_slug}/discovery")
async def get_skill_discovery_form(skill_slug: str, auth: RequireAuth) -> list[dict[str, Any]]:
    """Return one skill's discovery form."""
    _require_principal(auth)
    _require_ready()
    from maistro_design.types import SkillNotFoundError

    try:
        form = await _ENGINE.run_discovery(skill_slug)
    except SkillNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return list(form)


@router.get("/packs")
async def list_design_packs(auth: RequireAuth) -> list[dict[str, Any]]:
    """List domain packs. Packs do not require a started engine."""
    _require_principal(auth)
    try:
        from maistro_design.packs import PackRegistry
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Design service unavailable: maistro-design is not installed",
        ) from exc
    return [summary.model_dump(mode="json") for summary in PackRegistry.builtin().summaries()]


@router.get("/systems")
async def list_design_systems(auth: RequireAuth) -> dict[str, Any]:
    """List registered design systems and the startup status."""
    _require_principal(auth)
    _require_ready()
    from maistro_design.systems.importer import ORIGIN_EXTERNAL

    systems = [
        {
            "slug": system.slug,
            "name": system.name,
            "description": system.description,
            "origin": system.metadata.get("origin", ORIGIN_EXTERNAL),
            "trust_tier": system.trust_tier.value,
            "color_count": len(system.colors),
            "spacing_count": len(system.spacing),
            "personas": system.metadata.get("personas"),
        }
        for system in sorted(_ENGINE.systems.list_all(), key=lambda item: item.slug)
    ]
    return {
        "systems": systems,
        "ready": True,
        "cause": None,
        "bundled_count": len(systems),
    }


@router.get("/projects")
async def list_design_projects(
    auth: RequireAuth,
    workspace_id: str = Query(min_length=1),
    skill_slug: str | None = None,
) -> list[dict[str, Any]]:
    """List design projects in one Workspace."""
    await _require_member(auth, workspace_id)
    store = _require_store()
    if skill_slug:
        projects = await store.list_by_skill(skill_slug, workspace_id)
    else:
        projects = await store.list_by_org(workspace_id)
    return [project.to_dict() for project in projects]


@router.get("/projects/{project_id}")
async def get_design_project(
    project_id: str,
    auth: RequireAuth,
    workspace_id: str = Query(min_length=1),
) -> dict[str, Any]:
    """Fetch one design project in the caller's Workspace."""
    await _require_member(auth, workspace_id)
    store = _require_store()
    project = await store.get(project_id, org_id=workspace_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    payload = dict(project.to_dict())
    payload["outputs"] = [output.to_dict() for output in project.outputs]
    return payload


@router.post("/projects")
async def create_design_project(
    body: DiscoveryBody,
    auth: RequireAuth,
    workspace_id: str = Query(min_length=1),
) -> dict[str, Any]:
    """Prepare and persist a design project. This does not render visuals."""
    actor = await _require_member(auth, workspace_id)
    store = _require_store()
    if _RUN_STORE is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Design execution unavailable: canonical execution spine is not wired",
        )
    from maistro_design.canonical_execution import DesignCanonicalExecution
    from maistro_design.trust import TrustTier
    from maistro_design.types import (
        DesignError,
        DesignSystemNotFoundError,
        DiscoveryIncompleteError,
        DiscoveryResult,
        SkillNotFoundError,
    )

    workspace_store = get_workspace_store()
    root = await workspace_store.project_store.root_for_workspace(workspace_id, principal_id=actor)
    try:
        discovery = DiscoveryResult(
            skill_slug=body.skill_slug,
            responses=body.responses,
            design_system_slug=body.design_system_slug,
            trust_tier=TrustTier(body.trust_tier),
        )
        engine = _ENGINE
        engine._project_store = store

        async def _prepare() -> Any:
            return await engine.generate(discovery, org_id=workspace_id, team_id=None)

        execution = DesignCanonicalExecution(
            _RUN_STORE,
            workspace_id=workspace_id,
            project_id=root.project_id,
        )
        project = await execution.generate(
            discovery=discovery,
            operation=_prepare,
            actor_principal_id=actor,
        )
    except SkillNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DesignSystemNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DiscoveryIncompleteError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except DesignError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return dict(project.to_dict())


async def _scoped_project(project_id: str, auth: RequireAuth, workspace_id: str) -> Any:
    await _require_member(auth, workspace_id)
    store = _require_store()
    project = await store.get(project_id, org_id=workspace_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


@router.post("/projects/{project_id}/render")
async def start_design_project_render(
    project_id: str,
    auth: RequireAuth,
    workspace_id: str = Query(min_length=1),
) -> dict[str, Any]:
    """Refuse render until the canonical Canvas seam exists."""
    await _scoped_project(project_id, auth, workspace_id)
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=(
            "Design rendering is unavailable until the canonical Canvas rendering seam is enabled"
        ),
    )


@router.get("/projects/{project_id}/render/{job_id}")
async def get_design_render_job(
    project_id: str,
    job_id: str,
    auth: RequireAuth,
    workspace_id: str = Query(min_length=1),
) -> dict[str, Any]:
    """Refuse render-job polling until the canonical Canvas seam exists."""
    del job_id
    await _scoped_project(project_id, auth, workspace_id)
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=(
            "Design render-job polling is unavailable until the canonical "
            "Canvas rendering seam is enabled"
        ),
    )


@router.post("/projects/{project_id}/consistency")
async def evaluate_design_consistency(
    project_id: str,
    snapshot: dict[str, Any],
    auth: RequireAuth,
    workspace_id: str = Query(min_length=1),
) -> dict[str, Any]:
    """Evaluate one creative snapshot. The evaluation does not rewrite the project."""
    await _scoped_project(project_id, auth, workspace_id)
    from pydantic import ValidationError

    from maistro_design.consistency import CreativeProjectSnapshot, evaluate_project_snapshot

    try:
        parsed = CreativeProjectSnapshot.model_validate(snapshot)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="consistency snapshot is invalid") from exc
    if parsed.project_id != project_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="snapshot project_id does not match the requested project",
        )
    return dict(evaluate_project_snapshot(parsed).model_dump(mode="json"))
