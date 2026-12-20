"""Workspace-scoped conversation session index + SessionStore transcripts (#1822).

Metadata (owner, Workspace, title, timestamps) lives in a service-owned
JsonStore — the same durability wiring as Home layouts (#1048), not a new
row in the retiring `stores.py` ledger. Transcript bodies go through the
maistro SessionStore (container.session_store when the engine is up; an
in-memory twin when tests run without a Container).

Unscoped legacy `stores.chat_sessions` rows are not migrated and remain
unreachable through these APIs (AC-6). Disposition: **quarantine in place** —
no broad admin/membership bypass. Any future attach-or-delete migration is
owned by the #1822 closeout follow-up (not this module's runtime path).

Session `kind` (`chat` | `workspace_agent`) identifies the Workspace Agent
dock's transcript; it replaced matching on the dock title ("Workspace Agent" /
"Workshop Agent"), which any user session could share. Rows written before
`kind` existed load as `chat`. Migration: the first `workspace_agent` create
for a (user, Workspace) adopts that user's oldest pre-`kind` dock row there,
once, so existing dock history is carried over rather than silently replaced
(see `_adopt_legacy_dock_session` for the bounds).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import stores
from fastapi import HTTPException
from models.schemas import ChatSessionKind
from pydantic import BaseModel, ConfigDict, Field

from maistro.sessions.search import SessionSummary, search_sessions
from maistro.sessions.store import InMemorySessionStore
from services.model_store import JsonStore

logger = logging.getLogger("hive.conversation_sessions")

STORE_NAME = "conversation_sessions"
_SESSION_MISSING = "session not found"

session_meta_store: JsonStore = stores.register_json_store(JsonStore(STORE_NAME))

#: Module-level twin so unit tests without an engine Container still exercise
#: append/get/idempotence against a real SessionStore implementation.
_fallback_session_store = InMemorySessionStore()


class ConversationSessionRecord(BaseModel):
    """Durable index row. Transcript body is not stored here."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    user_id: str
    workspace_id: str
    # The Project scope the session's latest turns ran in (#2556), when the
    # client named one. Optional with a None default so rows written before
    # the field keep loading. Quick chat and full conversation share this row;
    # a Project switch rewrites it, while each turn's own binding — the one
    # late streaming frames and tool calls are judged against — is fixed at
    # admission, so a switch mid-stream cannot retroactively reattribute the
    # in-flight turn to the Project just left.
    project_id: str | None = None
    # The active nested worksurface view (#2809), when verified for this owner.
    view_id: str | None = None
    title: str
    # What the session is for (`models.schemas.ChatSessionKind`). Defaulted so
    # rows written before the field load as ordinary chats; the Workspace
    # Agent dock adopts only `workspace_agent` rows, never a title match.
    kind: ChatSessionKind = "chat"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def _now() -> datetime:
    return datetime.now(UTC)


def _session_store() -> Any:
    """Prefer the Container's SessionStore; fall back to the in-memory twin."""
    try:
        from services import chat_runs

        container = chat_runs._container()
    except Exception:
        container = None
    store = getattr(container, "session_store", None) if container is not None else None
    if store is not None:
        return store
    return _fallback_session_store


def _load(session_id: str) -> ConversationSessionRecord | None:
    raw = session_meta_store.get(session_id)
    if not isinstance(raw, dict):
        return None
    try:
        return ConversationSessionRecord.model_validate(raw)
    except Exception:
        logger.warning("conversation session %r metadata was unreadable", session_id)
        return None


def _write(record: ConversationSessionRecord) -> ConversationSessionRecord:
    # A row loaded without a stored `kind` (written before the field existed)
    # keeps it unstored on rewrite (turn append, Project scope): that absence
    # is the only durable mark `adopt_legacy_dock_session` can trust, and a
    # rewrite must not turn a legacy row into an explicit `chat` row.
    exclude = None if "kind" in record.model_fields_set else {"kind"}
    session_meta_store[record.session_id] = record.model_dump(mode="json", exclude=exclude)
    return record


async def _require_member(user_id: str, workspace_id: str) -> None:
    from services import workspace_authority

    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        raise HTTPException(status_code=404, detail="workspace not found")


def require_owned(
    user_id: str,
    session_id: str,
    workspace_id: str | None = None,
) -> ConversationSessionRecord:
    """The caller's session, or the same 404 for missing / foreign / wrong Workspace."""
    record = _load(session_id)
    if record is None or record.user_id != user_id:
        raise HTTPException(status_code=404, detail=_SESSION_MISSING)
    if workspace_id is not None and record.workspace_id != workspace_id:
        raise HTTPException(status_code=404, detail=_SESSION_MISSING)
    return record


#: The titles the Workspace/Workshop Agent dock gave its session before `kind`
#: existed (before and after #2881). Used only by `_adopt_legacy_dock_session`,
#: never to find a current session.
LEGACY_DOCK_SESSION_TITLES: frozenset[str] = frozenset({"Workspace Agent", "Workshop Agent"})


def _adopt_legacy_dock_session(user_id: str, workspace_id: str) -> ConversationSessionRecord | None:
    """One-time adoption of a pre-`kind` dock transcript as `workspace_agent`.

    Before sessions carried a `kind`, the dock found its transcript by the
    title "Workspace Agent" (later renamed to "Workshop Agent" in #2881).
    Those rows load as `chat`, so without this the dock would open an empty
    new session and the user's existing dock history (including brief-interview
    exchanges persisted there on purpose) would silently drop out of the dock.

    Bounded so it cannot reopen the title-spoofing hole `kind` closed:

    * only rows with **no stored `kind`** qualify — every row written since the
      field exists stores one (`create` sets it explicitly, and `_write` keeps
      a legacy row's absence intact on rewrite), so a session created today
      with either title is never adopted;
    * only rows owned by this user in this Workspace;
    * only when the user has no `workspace_agent` session there yet, and only
      the oldest candidate — after it is adopted (its `kind` is stored), the
      same (user, Workspace) never adopts again.
    """
    candidates: list[ConversationSessionRecord] = []
    for key in list(session_meta_store.keys()):
        raw = session_meta_store.get(key)
        if not isinstance(raw, dict):
            continue
        if raw.get("user_id") != user_id or raw.get("workspace_id") != workspace_id:
            continue
        if raw.get("kind") == "workspace_agent":
            return None
        if "kind" in raw or raw.get("title") not in LEGACY_DOCK_SESSION_TITLES:
            continue
        record = _load(key)
        if record is not None:
            candidates.append(record)
    if not candidates:
        return None
    oldest = min(candidates, key=lambda record: record.created_at)
    return _write(oldest.model_copy(update={"kind": "workspace_agent"}))


async def create(
    user_id: str, workspace_id: str, title: str, *, kind: ChatSessionKind = "chat"
) -> ConversationSessionRecord:
    """Create a session — or, for the dock, adopt its pre-`kind` transcript once.

    A `workspace_agent` create first tries `_adopt_legacy_dock_session`, so an
    existing user's dock history carries over the first time the dock opens
    after `kind` shipped instead of being replaced by an empty session.
    """
    await _require_member(user_id, workspace_id)
    if kind == "workspace_agent":
        adopted = _adopt_legacy_dock_session(user_id, workspace_id)
        if adopted is not None:
            return adopted
    t = _now()
    record = ConversationSessionRecord(
        session_id=str(uuid4()),
        user_id=user_id,
        workspace_id=workspace_id,
        title=title or "New chat",
        kind=kind,
        created_at=t,
        updated_at=t,
    )
    return _write(record)


async def list_for(
    user_id: str,
    workspace_id: str,
    *,
    query: str = "",
) -> list[ConversationSessionRecord]:
    """List this caller's Workspace sessions, optionally filtered by ADR-048 search.

    Empty ``query`` keeps the product ``updated_at`` descending order. A
    non-empty ``query`` filters title + transcript body through
    ``maistro.sessions.search.search_sessions`` (snippet/cursor pagination
    stay available to callers that map the page themselves).
    """
    await _require_member(user_id, workspace_id)
    out: list[ConversationSessionRecord] = []
    for key in list(session_meta_store.keys()):
        record = _load(key)
        if record is None:
            continue
        if record.user_id == user_id and record.workspace_id == workspace_id:
            out.append(record)

    # Always route through search_sessions so ADR-048 stays on the product
    # list path (disposition root: conversation_sessions / routes.chat).
    summaries: list[SessionSummary] = []
    store = _session_store()
    for record in out:
        transcript: list[dict[str, str]] = []
        if query:
            # Full retained transcript, not `get_history`'s model-context
            # window: a query matching a message older than the last
            # ``max_messages`` must still hit the session (ADR-048).
            transcript = list(await store.transcript(record.session_id))
        body_parts = [record.title, *(str(m.get("content", "")) for m in transcript)]
        summaries.append(
            SessionSummary(
                session_id=record.session_id,
                started_at=record.created_at,
                message_count=len(transcript),
                title=record.title,
                body="\n".join(body_parts),
            )
        )
    page = search_sessions(
        summaries,
        query=query,
        limit=max(len(summaries), 1),
    )
    by_id = {record.session_id: record for record in out}
    matched = [by_id[item.session_id] for item in page.items if item.session_id in by_id]
    if query:
        return matched
    return sorted(matched, key=lambda record: record.updated_at, reverse=True)


async def get(
    user_id: str, session_id: str
) -> tuple[ConversationSessionRecord, list[dict[str, str]]]:
    record = require_owned(user_id, session_id)
    history = await _session_store().get_history(session_id)
    return record, list(history)


async def delete(user_id: str, session_id: str) -> bool:
    """Remove one of this owner's sessions; silent for missing/foreign (no oracle)."""
    record = _load(session_id)
    if record is None or record.user_id != user_id:
        return False
    session_meta_store.pop(session_id, None)
    await _session_store().delete_session(session_id)
    return True


async def append_turn(
    session_id: str,
    messages: list[dict[str, str]],
    turn_id: str | None = None,
) -> None:
    """Append a turn to the SessionStore and bump the metadata timestamp.

    `turn_id` is the SessionStore idempotence key (ADR-083026-5fab): a retry
    with the same identity is a no-op at the transcript layer.
    """
    store = _session_store()
    already = False
    if turn_id is not None:
        provenance = getattr(store, "turn_provenance", None)
        if callable(provenance) and provenance(session_id, turn_id) is not None:
            already = True
    await store.append_messages(session_id, messages, turn_id=turn_id)
    if already:
        return
    record = _load(session_id)
    if record is None:
        return
    _write(record.model_copy(update={"updated_at": _now()}))


async def set_project_scope(
    user_id: str,
    session_id: str,
    workspace_id: str,
    project_id: str,
    view_id: str | None = None,
) -> bool:
    """Record the session's current Project (and optional worksurface view) scope, or False.

    Fail closed: a Project the caller cannot see — unknown, foreign, or in
    another Workspace — leaves the prior scope untouched and returns False,
    exactly the refusal the composition routes give, so chat can never attach
    a session to a Project the session's owner cannot compose.
    """
    from services import project_composition, worksurface_views

    record = require_owned(user_id, session_id, workspace_id=workspace_id)
    try:
        await project_composition.authorize_composition(user_id, workspace_id, project_id)
    except project_composition.ProjectCompositionDenied:
        return False
    verified_view: str | None = None
    if isinstance(view_id, str) and view_id.strip():
        try:
            worksurface_views.ensure_view_exists(
                workspace_id, project_id, view_id.strip(), owner_id=user_id
            )
            verified_view = view_id.strip()
        except worksurface_views.ViewNotFoundError:
            verified_view = None
    record = record.model_copy(
        update={
            "project_id": project_id,
            "view_id": verified_view,
            "updated_at": _now(),
        }
    )
    _write(record)
    return True


def get_session_workspace(session_id: str) -> str | None:
    """The Workspace a session row belongs to, or None when it does not exist.

    Read-only seam for callers that already hold an admitted turn and only
    need to confirm the session's Workspace before recording Project scope
    (#2556); never an authorization answer by itself.
    """
    record = _load(session_id)
    return record.workspace_id if record is not None else None


def reset_for_tests() -> None:
    """Clear metadata and the fallback transcript twin between tests."""
    for key in list(session_meta_store.keys()):
        session_meta_store.pop(key, None)
    global _fallback_session_store
    _fallback_session_store = InMemorySessionStore()
