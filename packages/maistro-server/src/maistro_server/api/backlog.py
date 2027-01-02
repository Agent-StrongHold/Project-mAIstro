"""Workspace BacklogItem API (#98, #100).

Workspace membership is the boundary: any member reads, only a CONTRIBUTOR or
OWNER writes, and an outsider -- or an id from another Workspace -- gets 404 so
the route never discloses what exists elsewhere. Field edits are a
compare-and-set on `expected_version`; a stale one gets 409 with the item as it
now stands, so the UI or agent can rebase instead of overwriting.

#100 adds the claim service over the same boundary: claim/renew/release are
contributor writes on one atomic, fenced lease per item, and every read of the
item already shows the current claimant, lease and fence -- that is the UI's
claim state, with no second source of truth.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any, Self

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from maistro.workspaces import WorkspaceStore
from maistro.workspaces.backlog import (
    DEFAULT_LEASE_SECONDS,
    BacklogClaim,
    BacklogClaimHeld,
    BacklogClaimRefused,
    BacklogItem,
    BacklogItemAlreadyExists,
    BacklogItemNotFound,
    BacklogItemStatus,
    BacklogItemStore,
    BacklogRelationError,
    BacklogStaleFence,
    BacklogVersionConflict,
    GoalReference,
)
from maistro.workspaces.backlog_history import (
    BacklogHistoryEventKind,
    BacklogHistoryStore,
    BacklogSubject,
    recording,
)
from maistro_server.api.auth import RequireAuth
from maistro_server.api.backlog_history import get_backlog_history_store
from maistro_server.api.workspace_access import (
    get_workspace_store,
    require_workspace_membership,
    user_id,
)

router = APIRouter(prefix="/{workspace_id}/backlog", tags=["backlog"])

# The request-body fields carrying inline vulture ``V107`` markers are
# pydantic's serialization surface: the routes forward them through
# ``model_dump()`` and the store persists that payload, so static name-level
# scanning cannot see an attribute read. The route handlers carry ``V103``
# because FastAPI's decorator registers them for dispatch, which import
# scanning cannot see. The declarations carry inline vulture markers instead
# of ledger debt — the same disposition as the Goal revision contract
# (maistro.goals.model, #805/#806).


class _Conflict(Exception):
    def __init__(self, current: BacklogItem) -> None:
        self.current = current


def get_backlog_store(request: Request) -> BacklogItemStore:
    """The BacklogItem store the process Container selected."""
    try:
        store: BacklogItemStore | None = request.app.state.container.backlog_store
    except AttributeError:
        store = None
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No BacklogItem store is configured",
        )
    return store


class _ItemFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_key: str | None = None
    description: str = ""
    status: BacklogItemStatus = BacklogItemStatus.PROPOSED
    priority: str | None = None
    risk: str | None = None
    source: str | None = None
    owner_principal_id: str | None = None  # noqa: V107
    milestone: str | None = None
    acceptance_refs: list[str] = Field(default_factory=list)  # noqa: V107
    evidence_refs: list[str] = Field(default_factory=list)
    spec_refs: list[str] = Field(default_factory=list)  # noqa: V107
    scenario_refs: list[str] = Field(default_factory=list)  # noqa: V107
    allowed_scope: list[str] = Field(default_factory=list)  # noqa: V107
    protected_scope: list[str] = Field(default_factory=list)  # noqa: V107
    autonomy_mode: str | None = None  # noqa: V107
    rank: float = 0.0
    paused: bool = False
    pinned: bool = False
    goal_ref: GoalReference | None = None  # noqa: V107


class CreateBacklogItemBody(_ItemFields):
    project_id: str = Field(min_length=1, pattern=r"\S")
    title: str = Field(min_length=1, pattern=r"\S")
    parent_item_id: str | None = None


#: The BacklogItem fields an update may clear by sending ``null``.
_NULLABLE_FIELDS = frozenset(
    {
        "external_key",
        "priority",
        "risk",
        "source",
        "owner_principal_id",
        "milestone",
        "autonomy_mode",
        "archived_at",
        "goal_ref",
        "fence_token",
    }
)


class ClaimBacklogItemBody(BaseModel):
    """Who is claiming, and on what terms (#100).

    The authenticated principal is always recorded; `agent_id` adds the Agent
    acting (delegated Agent, persistent Workspace Agent), `run_id` the
    canonical Run the claim progresses, and `scope` declares what the claimant
    intends to work in -- checked against the item's allowed/protected scope.
    """

    model_config = ConfigDict(extra="forbid")

    agent_id: str | None = None  # noqa: V107
    run_id: str | None = None  # noqa: V107
    scope: list[str] = Field(default_factory=list)  # noqa: V107
    lease_seconds: float = Field(default=DEFAULT_LEASE_SECONDS, gt=0)


class RenewClaimBody(BaseModel):
    """Extend the live claim's lease; only the live fence may renew."""

    model_config = ConfigDict(extra="forbid")

    fence_token: int = Field(ge=1)
    lease_seconds: float = Field(gt=0)


class ReleaseClaimBody(BaseModel):
    """Give the claim up; only the live fence may release it."""

    model_config = ConfigDict(extra="forbid")

    fence_token: int = Field(ge=1)


class ReorderBacklogItemBody(BaseModel):
    """Move an item's rank. A drag cannot enter the blocked status."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    rank: float = Field(allow_inf_nan=False)
    status: BacklogItemStatus | None = None
    fence_token: int | None = None  # noqa: V107


class BlockBacklogItemBody(BaseModel):
    """Park an item. The reason is the evidence the block is recorded with."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    reason: str
    fence_token: int | None = None  # noqa: V107


class UnblockBacklogItemBody(BaseModel):
    """Clear a block and restore the status the item held before it."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    fence_token: int | None = None  # noqa: V107


class DecomposeChildBody(BaseModel):
    """One child a decomposition creates under the parent item."""

    model_config = ConfigDict(extra="forbid")

    title: str
    description: str = ""


class DecomposeBacklogItemBody(BaseModel):
    """Split an item into children. The parent stays as the umbrella."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    children: list[DecomposeChildBody]
    fence_token: int | None = None  # noqa: V107


class DecomposeResult(BaseModel):
    """The bumped parent and the children the decomposition created."""

    model_config = ConfigDict(extra="forbid")

    parent: BacklogItem
    children: list[BacklogItem]


class UpdateBacklogItemBody(BaseModel):
    """Only the fields sent are changed; `expected_version` is mandatory."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    project_id: str | None = Field(default=None, min_length=1, pattern=r"\S")
    title: str | None = Field(default=None, min_length=1, pattern=r"\S")
    external_key: str | None = None
    description: str | None = None
    status: BacklogItemStatus | None = None
    priority: str | None = None
    risk: str | None = None
    source: str | None = None
    owner_principal_id: str | None = None  # noqa: V107
    milestone: str | None = None
    acceptance_refs: list[str] | None = None  # noqa: V107
    evidence_refs: list[str] | None = None
    spec_refs: list[str] | None = None  # noqa: V107
    scenario_refs: list[str] | None = None  # noqa: V107
    allowed_scope: list[str] | None = None  # noqa: V107
    protected_scope: list[str] | None = None  # noqa: V107
    autonomy_mode: str | None = None  # noqa: V107
    rank: float | None = None
    paused: bool | None = None
    pinned: bool | None = None
    archived_at: datetime | None = None
    goal_ref: GoalReference | None = None  # noqa: V107
    #: The live claim's fence, required to edit an actively claimed item
    #: (#100). Absent means "no fence presented".
    fence_token: int | None = None  # noqa: V107

    @model_validator(mode="after")  # noqa: V105
    def _no_null_for_required_fields(self) -> Self:
        nulled = sorted(
            name
            for name in self.model_fields_set
            if getattr(self, name) is None and name not in _NULLABLE_FIELDS
        )
        if nulled:
            raise ValueError(f"{', '.join(nulled)} cannot be null")
        return self


class SetParentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    parent_item_id: str | None


@contextmanager
def _store_errors() -> Iterator[None]:
    """Translate the store's refusals into the route's status codes."""
    try:
        yield
    except BacklogVersionConflict as exc:
        raise _Conflict(exc.current_item) from exc
    except BacklogClaimHeld as exc:
        # Same shape as a stale edit: the current item shows who holds the
        # claim, the fence it carries, and the lease it runs on.
        raise _Conflict(exc.current_item) from exc
    except BacklogStaleFence as exc:
        raise _Conflict(exc.current_item) from exc
    except BacklogClaimRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"BacklogItem claim refused: {exc.reason}",
        ) from exc
    except BacklogItemNotFound as exc:
        raise _not_found() from exc
    except BacklogRelationError as exc:
        if exc.kind == "cross_workspace":
            raise _not_found() from exc
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except BacklogItemAlreadyExists as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="BacklogItem already exists"
        ) from exc
    except ValueError as exc:
        # Checked by BacklogItem rather than the request body: FastAPI's own
        # 422 echoes the input, and a non-finite rank cannot be encoded.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="BacklogItem field values are invalid",
        ) from exc


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BacklogItem not found")


def _conflict_response(conflict: _Conflict) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "detail": "BacklogItem version conflict",
            "current": conflict.current.model_dump(mode="json"),
        },
    )


async def _require_reader(workspace_store: WorkspaceStore, workspace_id: str, auth: Any) -> None:
    await require_workspace_membership(workspace_store, workspace_id, user_id(auth))


async def _require_contributor(
    workspace_store: WorkspaceStore, workspace_id: str, auth: Any
) -> None:
    membership = await require_workspace_membership(workspace_store, workspace_id, user_id(auth))
    if not membership.can_contribute:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace contributor permission required",
        )


async def _require_item(store: BacklogItemStore, workspace_id: str, item_id: str) -> BacklogItem:
    item = await store.get(item_id)
    if item is None or item.workspace_id != workspace_id:
        raise _not_found()
    return item


WorkspaceStoreDep = Annotated[WorkspaceStore, Depends(get_workspace_store)]
BacklogStoreDep = Annotated[BacklogItemStore, Depends(get_backlog_store)]
BacklogHistoryStoreDep = Annotated[BacklogHistoryStore, Depends(get_backlog_history_store)]


def _refuse_blocked_without_evidence(item_status: BacklogItemStatus | None) -> None:
    if item_status is BacklogItemStatus.BLOCKED:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Blocking requires a reason; use the block route",
        )


def _subject(item: BacklogItem) -> BacklogSubject:
    return BacklogSubject(
        workspace_id=item.workspace_id,
        project_id=item.project_id,
        item_id=item.item_id,
    )


async def _update_item(
    store: BacklogItemStore,
    item_id: str,
    *,
    expected_version: int,
    changes: dict[str, Any],
    fence_token: int | None,
) -> BacklogItem | JSONResponse:
    try:
        with _store_errors():
            return await store.update(
                item_id,
                expected_version=expected_version,
                changes=changes,
                fence_token=fence_token,
            )
    except _Conflict as conflict:
        return _conflict_response(conflict)


async def _status_before_block(
    history: BacklogHistoryStore, item: BacklogItem
) -> BacklogItemStatus:
    events = await history.history_for_item(
        item.workspace_id,
        item.item_id,
        kind=BacklogHistoryEventKind.STATUS_MOVED,
    )
    for event in reversed(events):
        if event.to_status != BacklogItemStatus.BLOCKED.value or not event.from_status:
            continue
        try:
            return BacklogItemStatus(event.from_status)
        except ValueError:
            continue
    return BacklogItemStatus.PROPOSED


async def _history_or_restore(
    store: BacklogItemStore,
    item_id: str,
    *,
    updated: BacklogItem,
    previous_status: BacklogItemStatus,
    fence_token: int | None,
    write: Callable[[], Awaitable[None]],
) -> None:
    """Keep the item's status aligned with the history that must accompany it.

    The item store and the history journal commit separately. If the journal
    write fails after the status change, restore the prior status so a later
    unblock cannot invent a status the failed request never recorded.
    """
    try:
        await write()
    except Exception:
        await _update_item(
            store,
            item_id,
            expected_version=updated.version,
            changes={"status": previous_status},
            fence_token=fence_token,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Backlog history could not be recorded",
        ) from None


@router.get("", response_model=list[BacklogItem])  # noqa: V103
async def list_backlog_items(
    workspace_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
    project_id: Annotated[str | None, Query()] = None,
    item_status: Annotated[BacklogItemStatus | None, Query(alias="status")] = None,
) -> list[BacklogItem]:
    await _require_reader(workspace_store, workspace_id, auth)
    return await store.list(workspace_id, project_id=project_id, status=item_status)


@router.post("", response_model=BacklogItem, status_code=status.HTTP_201_CREATED)  # noqa: V103
async def create_backlog_item(
    workspace_id: str,
    body: CreateBacklogItemBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogItem:
    await _require_contributor(workspace_store, workspace_id, auth)
    _refuse_blocked_without_evidence(body.status)
    with _store_errors():
        item = BacklogItem(workspace_id=workspace_id, **body.model_dump())
        return await store.create(item)


@router.get("/{item_id}", response_model=BacklogItem)  # noqa: V103
async def get_backlog_item(
    workspace_id: str,
    item_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogItem:
    await _require_reader(workspace_store, workspace_id, auth)
    return await _require_item(store, workspace_id, item_id)


@router.patch(  # noqa: V103
    "/{item_id}",
    response_model=BacklogItem,
    responses={status.HTTP_409_CONFLICT: {"description": "Stale expected_version"}},
)
async def update_backlog_item(
    workspace_id: str,
    item_id: str,
    body: UpdateBacklogItemBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogItem | JSONResponse:
    await _require_contributor(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    changes = body.model_dump(exclude_unset=True, exclude={"expected_version", "fence_token"})
    _refuse_blocked_without_evidence(body.status)
    return await _update_item(
        store,
        item_id,
        expected_version=body.expected_version,
        changes=changes,
        fence_token=body.fence_token,
    )


@router.put(  # noqa: V103
    "/{item_id}/parent",
    response_model=BacklogItem,
    responses={status.HTTP_409_CONFLICT: {"description": "Stale version or cycle"}},
)
async def set_backlog_item_parent(
    workspace_id: str,
    item_id: str,
    body: SetParentBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogItem | JSONResponse:
    await _require_contributor(workspace_store, workspace_id, auth)
    current = await _require_item(store, workspace_id, item_id)
    if current.version != body.expected_version:
        return _conflict_response(_Conflict(current))
    if body.parent_item_id is not None:
        await _require_item(store, workspace_id, body.parent_item_id)
    try:
        with _store_errors():
            return await store.set_parent(
                item_id, body.parent_item_id, expected_version=body.expected_version
            )
    except _Conflict as conflict:
        return _conflict_response(conflict)


@router.post(  # noqa: V103
    "/{item_id}/reorder",
    response_model=BacklogItem,
    responses={status.HTTP_409_CONFLICT: {"description": "Stale expected_version"}},
)
async def reorder_backlog_item(
    workspace_id: str,
    item_id: str,
    body: ReorderBacklogItemBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogItem | JSONResponse:
    await _require_contributor(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    _refuse_blocked_without_evidence(body.status)
    changes: dict[str, Any] = {"rank": body.rank}
    if body.status is not None:
        changes["status"] = body.status
    return await _update_item(
        store,
        item_id,
        expected_version=body.expected_version,
        changes=changes,
        fence_token=body.fence_token,
    )


@router.post(  # noqa: V103
    "/{item_id}/block",
    response_model=BacklogItem,
    responses={status.HTTP_409_CONFLICT: {"description": "Stale expected_version"}},
)
async def block_backlog_item(
    workspace_id: str,
    item_id: str,
    body: BlockBacklogItemBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
    history: BacklogHistoryStoreDep,
) -> BacklogItem | JSONResponse:
    await _require_contributor(workspace_store, workspace_id, auth)
    current = await _require_item(store, workspace_id, item_id)
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Blocking requires a reason",
        )
    updated = await _update_item(
        store,
        item_id,
        expected_version=body.expected_version,
        changes={"status": BacklogItemStatus.BLOCKED},
        fence_token=body.fence_token,
    )
    if isinstance(updated, JSONResponse):
        return updated
    subject = _subject(updated)
    actor = user_id(auth)

    async def _record_block() -> None:
        if current.status is not BacklogItemStatus.BLOCKED:
            await recording.status_moved(
                history,
                subject,
                from_status=current.status.value,
                to_status=BacklogItemStatus.BLOCKED.value,
                reason=reason,
                actor_principal_id=actor,
            )
        await recording.blocker_recorded(
            history,
            subject,
            blocker_reason=reason,
            actor_principal_id=actor,
        )

    await _history_or_restore(
        store,
        item_id,
        updated=updated,
        previous_status=current.status,
        fence_token=body.fence_token,
        write=_record_block,
    )
    return updated


@router.post(  # noqa: V103
    "/{item_id}/unblock",
    response_model=BacklogItem,
    responses={status.HTTP_409_CONFLICT: {"description": "Stale expected_version or not blocked"}},
)
async def unblock_backlog_item(
    workspace_id: str,
    item_id: str,
    body: UnblockBacklogItemBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
    history: BacklogHistoryStoreDep,
) -> BacklogItem | JSONResponse:
    await _require_contributor(workspace_store, workspace_id, auth)
    current = await _require_item(store, workspace_id, item_id)
    if current.status is not BacklogItemStatus.BLOCKED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="BacklogItem is not blocked",
        )
    restored = await _status_before_block(history, current)
    updated = await _update_item(
        store,
        item_id,
        expected_version=body.expected_version,
        changes={"status": restored},
        fence_token=body.fence_token,
    )
    if isinstance(updated, JSONResponse):
        return updated
    subject = _subject(updated)
    actor = user_id(auth)

    async def _record_unblock() -> None:
        await recording.status_moved(
            history,
            subject,
            from_status=BacklogItemStatus.BLOCKED.value,
            to_status=restored.value,
            actor_principal_id=actor,
        )
        await recording.blocker_cleared(history, subject, actor_principal_id=actor)

    await _history_or_restore(
        store,
        item_id,
        updated=updated,
        previous_status=BacklogItemStatus.BLOCKED,
        fence_token=body.fence_token,
        write=_record_unblock,
    )
    return updated


@router.post(  # noqa: V103
    "/{item_id}/decompose",
    response_model=DecomposeResult,
    responses={status.HTTP_409_CONFLICT: {"description": "Stale expected_version"}},
)
async def decompose_backlog_item(
    workspace_id: str,
    item_id: str,
    body: DecomposeBacklogItemBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
    history: BacklogHistoryStoreDep,
) -> DecomposeResult | JSONResponse:
    await _require_contributor(workspace_store, workspace_id, auth)
    parent = await _require_item(store, workspace_id, item_id)
    titles = [child.title.strip() for child in body.children]
    if not titles or any(not title for title in titles):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Decomposition needs at least one titled child",
        )
    bumped = await _update_item(
        store,
        item_id,
        expected_version=body.expected_version,
        changes={},
        fence_token=body.fence_token,
    )
    if isinstance(bumped, JSONResponse):
        return bumped
    created: list[BacklogItem] = []
    with _store_errors():
        for child, title in zip(body.children, titles, strict=True):
            created.append(
                await store.create(
                    BacklogItem(
                        workspace_id=workspace_id,
                        project_id=bumped.project_id,
                        title=title,
                        description=child.description,
                        priority=bumped.priority,
                        source=bumped.source,
                        autonomy_mode=bumped.autonomy_mode,
                        allowed_scope=list(bumped.allowed_scope),
                        protected_scope=list(bumped.protected_scope),
                        parent_item_id=bumped.item_id,
                    )
                )
            )
    await recording.decomposition_recorded(
        history,
        _subject(bumped),
        child_item_ids=[child.item_id for child in created],
        parent_acceptance_refs=parent.acceptance_refs,
        actor_principal_id=user_id(auth),
    )
    return DecomposeResult(parent=bumped, children=created)


@router.post(  # noqa: V103
    "/{item_id}/claim",
    response_model=BacklogItem,
    responses={status.HTTP_409_CONFLICT: {"description": "Claimed, refused, or a stale fence"}},
)
async def claim_backlog_item(  # noqa: V103
    workspace_id: str,
    item_id: str,
    body: ClaimBacklogItemBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogItem | JSONResponse:
    """Take the item's claim (#100): atomic, policy-checked, fenced. The
    authenticated principal is the claimant of record; `agent_id` names the
    Agent acting under it."""
    await _require_contributor(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    try:
        with _store_errors():
            return await store.claim(
                item_id,
                principal_id=user_id(auth),
                agent_id=body.agent_id,
                run_id=body.run_id,
                scope=tuple(body.scope),
                lease_seconds=body.lease_seconds,
            )
    except _Conflict as conflict:
        return _conflict_response(conflict)


@router.post(  # noqa: V103
    "/{item_id}/claim/renew",
    response_model=BacklogItem,
    responses={status.HTTP_409_CONFLICT: {"description": "No live claim or a stale fence"}},
)
async def renew_backlog_item_claim(  # noqa: V103
    workspace_id: str,
    item_id: str,
    body: RenewClaimBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogItem | JSONResponse:
    await _require_contributor(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    try:
        with _store_errors():
            return await store.renew_claim(
                item_id,
                principal_id=user_id(auth),
                fence_token=body.fence_token,
                lease_seconds=body.lease_seconds,
            )
    except _Conflict as conflict:
        return _conflict_response(conflict)


@router.post(  # noqa: V103
    "/{item_id}/claim/release",
    response_model=BacklogItem,
    responses={status.HTTP_409_CONFLICT: {"description": "No live claim or a stale fence"}},
)
async def release_backlog_item_claim(  # noqa: V103
    workspace_id: str,
    item_id: str,
    body: ReleaseClaimBody,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogItem | JSONResponse:
    await _require_contributor(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    try:
        with _store_errors():
            return await store.release_claim(
                item_id, principal_id=user_id(auth), fence_token=body.fence_token
            )
    except _Conflict as conflict:
        return _conflict_response(conflict)


@router.get("/{item_id}/claim", response_model=BacklogClaim | None)  # noqa: V103
async def get_backlog_item_claim(  # noqa: V103
    workspace_id: str,
    item_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> BacklogClaim | None:
    """The item's live claim (#100), or ``null`` once the lease has expired.

    The canonical read for "who holds this work": claimant, fence and lease in
    one snapshot, and the check a consumer makes before launching later work
    for a claimed item."""
    await _require_reader(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    return await store.active_claim(item_id)


@router.get("/{item_id}/children", response_model=list[BacklogItem])  # noqa: V103
async def list_backlog_item_children(
    workspace_id: str,
    item_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> list[BacklogItem]:
    await _require_reader(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    return await store.children_of(item_id)


@router.get("/{item_id}/dependencies", response_model=list[BacklogItem])  # noqa: V103
async def list_backlog_item_dependencies(
    workspace_id: str,
    item_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> list[BacklogItem]:
    await _require_reader(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    return await store.dependencies_of(item_id)


@router.get("/{item_id}/dependents", response_model=list[BacklogItem])  # noqa: V103
async def list_backlog_item_dependents(
    workspace_id: str,
    item_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> list[BacklogItem]:
    await _require_reader(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    return await store.dependents_of(item_id)


@router.put("/{item_id}/dependencies/{depends_on_item_id}", status_code=status.HTTP_204_NO_CONTENT)  # noqa: V103
async def add_backlog_item_dependency(
    workspace_id: str,
    item_id: str,
    depends_on_item_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> None:
    await _require_contributor(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    await _require_item(store, workspace_id, depends_on_item_id)
    with _store_errors():
        await store.add_dependency(item_id, depends_on_item_id)


@router.delete(  # noqa: V103
    "/{item_id}/dependencies/{depends_on_item_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_backlog_item_dependency(
    workspace_id: str,
    item_id: str,
    depends_on_item_id: str,
    auth: RequireAuth,
    workspace_store: WorkspaceStoreDep,
    store: BacklogStoreDep,
) -> None:
    await _require_contributor(workspace_store, workspace_id, auth)
    await _require_item(store, workspace_id, item_id)
    with _store_errors():
        await store.remove_dependency(item_id, depends_on_item_id)


__all__ = ["get_backlog_store", "router"]
