"""Knowledge folders: the Workspace's saved sources, with provenance (decision D2).

A knowledge folder is a Workspace-scoped canonical resource owned here, in
hive-conductor, with an optional ``project_id`` naming the Project it belongs
to inside that Workspace. It holds saved items — a link, an image, a snippet,
a note or a citation — and each item keeps its provenance: what it is, where
it came from (url, source run/session), who saved it, whether a human or the
agent did the saving, and when.

Authority rules, in one place so the HTTP routes and the chat tool share them:

- membership is the Workspace's own (``workspace_authority``); a viewer reads
  but never writes;
- every saved string is scanned by the Warden (``chat_gate.gate_untrusted``)
  before it is stored, and a flagged or unscannable payload is refused —
  folder content can later be fed to a model, so it is untrusted input here;
- ``saved_by`` and ``saved_by_kind`` are stamped from the authenticated
  principal and the door the write came through, never from the payload.

A Goal links to a folder by reference: a separate ``goal_id <-> folder_id``
record in this module. The core Goal model is not touched, and a link never
copies folder content into the Goal.

"Create goal from folder" cannot write a Goal: Goals are created only at the
brief-interview commit boundary (``services.brief_commit``). It opens that
interview with the folder's item titles as context and records a pending
link; ``services.brief_chat`` links the folder when that same interview
commits.
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

import stores
from pydantic import BaseModel, ConfigDict, Field, field_validator

from services.model_store import JsonStore

logger = logging.getLogger("hive.knowledge")

FOLDERS_STORE = "knowledge_folders"
GOAL_LINKS_STORE = "knowledge_goal_links"
PENDING_GOAL_LINKS_STORE = "knowledge_pending_goal_links"

folder_store: JsonStore = stores.register_json_store(JsonStore(FOLDERS_STORE))
goal_link_store: JsonStore = stores.register_json_store(JsonStore(GOAL_LINKS_STORE))
pending_goal_link_store: JsonStore = stores.register_json_store(JsonStore(PENDING_GOAL_LINKS_STORE))

#: Input bounds. A folder is a reading list, not a data set: past these the
#: write is refused rather than growing one row without limit.
MAX_FOLDERS_PER_WORKSPACE = 200
MAX_ITEMS_PER_FOLDER = 500
MAX_NAME = 120
MAX_TITLE = 300
MAX_SNIPPET = 4000
MAX_URL = 2048
MAX_REF = 256
#: How many item titles seed a brief interview opened from a folder.
MAX_GOAL_CONTEXT_TITLES = 20

ItemKind = Literal["link", "image", "snippet", "note", "citation"]
ITEM_KINDS: tuple[str, ...] = ("link", "image", "snippet", "note", "citation")
SaverKind = Literal["human", "agent"]

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_lock = threading.Lock()


class KnowledgeError(Exception):
    """Base for every way a knowledge-folder operation refuses."""


class KnowledgeNotFound(KnowledgeError):
    """Missing, or in another Workspace. The two answer identically."""


class KnowledgeForbidden(KnowledgeError):
    """The caller may read this Workspace but not write to it."""


class KnowledgeRejected(KnowledgeError):
    """The payload failed validation, a bound, or the Warden scan."""


class KnowledgeUnavailable(KnowledgeError):
    """The scanner or a canonical dependency could not answer; nothing was written."""


class KnowledgeConflict(KnowledgeError):
    """The request is valid but the current state forbids it (e.g. an open brief)."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def _clean_text(value: str, *, field: str, max_len: int, required: bool) -> str:
    text = _CONTROL.sub("", value or "").strip()
    if required and not text:
        raise ValueError(f"{field} is required")
    if len(text) > max_len:
        raise ValueError(f"{field} is longer than {max_len} characters")
    return text


def _clean_ref(value: str | None, *, field: str) -> str | None:
    if value is None or value == "":
        return None
    if not _ID.fullmatch(value) or len(value) > MAX_REF:
        raise ValueError(f"{field} is not a valid identifier")
    return value


class KnowledgeItem(BaseModel):
    """One saved source and where it came from."""

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: ItemKind
    title: str
    url: str | None = None
    snippet: str = ""
    source_run_id: str | None = None
    source_session_id: str | None = None
    saved_by: str
    saved_by_kind: SaverKind
    saved_at: str


class KnowledgeFolder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    workspace_id: str
    project_id: str | None = None
    name: str
    created_by: str
    created_at: str
    updated_at: str
    items: list[KnowledgeItem] = Field(default_factory=list)


class ItemInput(BaseModel):
    """What a caller may say about an item. Provenance of the saver is not here."""

    model_config = ConfigDict(extra="forbid")

    kind: ItemKind
    title: str = Field(max_length=MAX_TITLE * 2)
    url: str | None = Field(default=None, max_length=MAX_URL)
    snippet: str = Field(default="", max_length=MAX_SNIPPET * 2)
    source_run_id: str | None = Field(default=None, max_length=MAX_REF)
    source_session_id: str | None = Field(default=None, max_length=MAX_REF)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        return _clean_text(value, field="title", max_len=MAX_TITLE, required=True)

    @field_validator("snippet")
    @classmethod
    def _snippet(cls, value: str) -> str:
        return _clean_text(value, field="snippet", max_len=MAX_SNIPPET, required=False)

    @field_validator("url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        url = value.strip()
        # Only web links. A `javascript:` or `data:` url rendered as a link is
        # a script the folder would hand to every reader.
        if not re.match(r"^https?://[^\s]+$", url, re.IGNORECASE):
            raise ValueError("url must be an http(s) link")
        return url

    @field_validator("source_run_id")
    @classmethod
    def _run(cls, value: str | None) -> str | None:
        return _clean_ref(value, field="source_run_id")

    @field_validator("source_session_id")
    @classmethod
    def _session(cls, value: str | None) -> str | None:
        return _clean_ref(value, field="source_session_id")


# ---------------------------------------------------------------------------
# Authority
# ---------------------------------------------------------------------------


async def require_member(user_id: str, workspace_id: str) -> None:
    """Membership, fail closed. Not a member and no Workspace look the same."""
    from services.workspace_authority import visible_view

    if not user_id or await visible_view(user_id, workspace_id) is None:
        raise KnowledgeNotFound("workspace not found")


async def require_writer(user_id: str, workspace_id: str) -> None:
    from services.workspace_authority import member_role

    await require_member(user_id, workspace_id)
    if await member_role(user_id, workspace_id) == "viewer":
        raise KnowledgeForbidden("read-only Workspace members cannot change knowledge folders")


async def _scan(payload: object, user_id: str) -> None:
    """The Warden at the user_input boundary; anything but clean refuses."""
    from services.chat_gate import REASON_FLAGGED, gate_untrusted

    decision = await gate_untrusted(payload, surface="knowledge_folder", user_id=user_id)
    if decision.allowed:
        return
    if decision.reason == REASON_FLAGGED:
        raise KnowledgeRejected("the security scan flagged this content; nothing was saved")
    raise KnowledgeUnavailable(
        f"the security scan could not run ({decision.reason}); nothing was saved"
    )


async def _check_project(user_id: str, workspace_id: str, project_id: str | None) -> None:
    if project_id is None:
        return
    from services import project_authority

    try:
        await project_authority.single_project(workspace_id, project_id, user_id)
    except project_authority.ProjectAuthorityUnavailable as exc:
        raise KnowledgeUnavailable(str(exc)) from exc
    except Exception as exc:
        raise KnowledgeNotFound("project not found") from exc


# ---------------------------------------------------------------------------
# Storage helpers
# ---------------------------------------------------------------------------


def _load(folder_id: str) -> KnowledgeFolder | None:
    raw = folder_store.get(folder_id)
    if not isinstance(raw, dict):
        return None
    try:
        return KnowledgeFolder.model_validate(raw)
    except Exception:
        logger.warning("knowledge folder %r was unreadable; treated as missing", folder_id)
        return None


def _save(folder: KnowledgeFolder) -> None:
    folder_store[folder.id] = folder.model_dump(mode="json")


def _get_in(workspace_id: str, folder_id: str) -> KnowledgeFolder:
    folder = _load(folder_id) if _ID.fullmatch(folder_id or "") else None
    if folder is None or folder.workspace_id != workspace_id:
        raise KnowledgeNotFound("folder not found")
    return folder


def _workspace_folders(workspace_id: str) -> list[KnowledgeFolder]:
    out: list[KnowledgeFolder] = []
    for key in list(folder_store.keys()):
        folder = _load(key)
        if folder is not None and folder.workspace_id == workspace_id:
            out.append(folder)
    return out


def summary(folder: KnowledgeFolder) -> dict[str, Any]:
    """The list shape: the folder without its items, plus the item count."""
    data = folder.model_dump(mode="json", exclude={"items"})
    data["item_count"] = len(folder.items)
    return data


# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------


async def list_folders(
    user_id: str, workspace_id: str, *, project_id: str | None = None
) -> list[KnowledgeFolder]:
    await require_member(user_id, workspace_id)
    folders = _workspace_folders(workspace_id)
    if project_id is not None:
        folders = [f for f in folders if f.project_id == project_id]
    return sorted(folders, key=lambda f: f.updated_at, reverse=True)


async def get_folder(user_id: str, workspace_id: str, folder_id: str) -> KnowledgeFolder:
    await require_member(user_id, workspace_id)
    return _get_in(workspace_id, folder_id)


def _validated_name(name: str) -> str:
    try:
        return _clean_text(name, field="name", max_len=MAX_NAME, required=True)
    except ValueError as exc:
        raise KnowledgeRejected(str(exc)) from exc


async def create_folder(
    user_id: str, workspace_id: str, *, name: str, project_id: str | None = None
) -> KnowledgeFolder:
    await require_writer(user_id, workspace_id)
    clean = _validated_name(name)
    try:
        project = _clean_ref(project_id, field="project_id")
    except ValueError as exc:
        raise KnowledgeRejected(str(exc)) from exc
    await _check_project(user_id, workspace_id, project)
    await _scan({"name": clean}, user_id)
    now = _now()
    folder = KnowledgeFolder(
        id=_new_id("kf"),
        workspace_id=workspace_id,
        project_id=project,
        name=clean,
        created_by=user_id,
        created_at=now,
        updated_at=now,
    )
    with _lock:
        if len(_workspace_folders(workspace_id)) >= MAX_FOLDERS_PER_WORKSPACE:
            raise KnowledgeRejected(
                f"this Workspace already holds {MAX_FOLDERS_PER_WORKSPACE} folders"
            )
        _save(folder)
    return folder


async def rename_folder(
    user_id: str, workspace_id: str, folder_id: str, *, name: str
) -> KnowledgeFolder:
    await require_writer(user_id, workspace_id)
    clean = _validated_name(name)
    _get_in(workspace_id, folder_id)
    await _scan({"name": clean}, user_id)
    with _lock:
        folder = _get_in(workspace_id, folder_id)
        folder = folder.model_copy(update={"name": clean, "updated_at": _now()})
        _save(folder)
    return folder


async def delete_folder(user_id: str, workspace_id: str, folder_id: str) -> None:
    await require_writer(user_id, workspace_id)
    with _lock:
        _get_in(workspace_id, folder_id)
        folder_store.pop(folder_id, None)
        # A link to a deleted folder points nowhere; drop it with the folder.
        for key, raw in list(goal_link_store.items()):
            if isinstance(raw, dict) and raw.get("folder_id") == folder_id:
                goal_link_store.pop(key, None)


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------


async def save_item(
    user_id: str,
    workspace_id: str,
    folder_id: str,
    item: ItemInput,
    *,
    saved_by_kind: SaverKind,
) -> KnowledgeItem:
    """Save one item. ``saved_by_kind`` is the door's, never the payload's."""
    await require_writer(user_id, workspace_id)
    _get_in(workspace_id, folder_id)
    await _scan(
        {"title": item.title, "url": item.url or "", "snippet": item.snippet},
        user_id,
    )
    saved = KnowledgeItem(
        id=_new_id("ki"),
        kind=item.kind,
        title=item.title,
        url=item.url,
        snippet=item.snippet,
        source_run_id=item.source_run_id,
        source_session_id=item.source_session_id,
        saved_by=user_id,
        saved_by_kind=saved_by_kind,
        saved_at=_now(),
    )
    with _lock:
        folder = _get_in(workspace_id, folder_id)
        if len(folder.items) >= MAX_ITEMS_PER_FOLDER:
            raise KnowledgeRejected(f"this folder already holds {MAX_ITEMS_PER_FOLDER} items")
        folder = folder.model_copy(
            update={"items": [*folder.items, saved], "updated_at": saved.saved_at}
        )
        _save(folder)
    return saved


async def remove_item(user_id: str, workspace_id: str, folder_id: str, item_id: str) -> None:
    await require_writer(user_id, workspace_id)
    with _lock:
        folder = _get_in(workspace_id, folder_id)
        kept = [i for i in folder.items if i.id != item_id]
        if len(kept) == len(folder.items):
            raise KnowledgeNotFound("item not found")
        _save(folder.model_copy(update={"items": kept, "updated_at": _now()}))


# ---------------------------------------------------------------------------
# Goal links — a reference record, never a field on the Goal
# ---------------------------------------------------------------------------


def _link_key(workspace_id: str, goal_id: str, folder_id: str) -> str:
    return f"{workspace_id}:{goal_id}:{folder_id}"


async def _require_goal(user_id: str, workspace_id: str, goal_id: str) -> None:
    from services import goal_inspection

    if not _ID.fullmatch(goal_id or ""):
        raise KnowledgeNotFound("goal not found")
    view = await goal_inspection.goal_view(user_id, goal_id, workspace_id=workspace_id)
    if view is None:
        raise KnowledgeNotFound("goal not found")


def _write_link(workspace_id: str, goal_id: str, folder_id: str, *, actor: str, via: str) -> dict:
    key = _link_key(workspace_id, goal_id, folder_id)
    existing = goal_link_store.get(key)
    if isinstance(existing, dict):
        return existing
    record = {
        "workspace_id": workspace_id,
        "goal_id": goal_id,
        "folder_id": folder_id,
        "linked_by": actor,
        "linked_via": via,
        "linked_at": _now(),
    }
    goal_link_store[key] = record
    return record


async def link_goal(user_id: str, workspace_id: str, folder_id: str, goal_id: str) -> dict:
    await require_writer(user_id, workspace_id)
    _get_in(workspace_id, folder_id)
    await _require_goal(user_id, workspace_id, goal_id)
    with _lock:
        _get_in(workspace_id, folder_id)
        return _write_link(workspace_id, goal_id, folder_id, actor=user_id, via="manual")


async def unlink_goal(user_id: str, workspace_id: str, folder_id: str, goal_id: str) -> None:
    await require_writer(user_id, workspace_id)
    _get_in(workspace_id, folder_id)
    if goal_link_store.pop(_link_key(workspace_id, goal_id, folder_id), None) is None:
        raise KnowledgeNotFound("link not found")


def _links(workspace_id: str) -> list[dict]:
    return [
        raw
        for raw in goal_link_store.values()
        if isinstance(raw, dict) and raw.get("workspace_id") == workspace_id
    ]


async def goals_for_folder(user_id: str, workspace_id: str, folder_id: str) -> list[dict]:
    await require_member(user_id, workspace_id)
    _get_in(workspace_id, folder_id)
    return sorted(
        (r for r in _links(workspace_id) if r.get("folder_id") == folder_id),
        key=lambda r: str(r.get("linked_at")),
    )


async def folders_for_goal(user_id: str, workspace_id: str, goal_id: str) -> list[dict]:
    """The goal's linked folders, as summaries. A link whose folder is gone is skipped."""
    await require_member(user_id, workspace_id)
    out: list[dict] = []
    for record in _links(workspace_id):
        if record.get("goal_id") != goal_id:
            continue
        folder = _load(str(record.get("folder_id")))
        if folder is None or folder.workspace_id != workspace_id:
            continue
        out.append({**summary(folder), "link": record})
    return sorted(out, key=lambda r: str(r["link"].get("linked_at")))


# ---------------------------------------------------------------------------
# Create goal from folder — through the brief interview, never a direct write
# ---------------------------------------------------------------------------


def _pending_key(user_id: str, workspace_id: str) -> str:
    return f"{user_id}:{workspace_id}"


def _interview_identity(state: Any) -> tuple[str, str]:
    transcript = getattr(state, "transcript", None) or []
    first_at = str(getattr(transcript[0], "at", "")) if transcript else ""
    return str(getattr(state, "opening", "")), first_at


async def start_goal_from_folder(user_id: str, workspace_id: str, folder_id: str) -> dict:
    """Open the brief interview seeded by this folder, and remember the link.

    Nothing is written to the Goal store here. The interview's own commit
    boundary decides whether a Goal exists; when it commits, the pending link
    below turns into a goal <-> folder link (``link_pending_goal``).
    """
    from services import brief_chat, brief_store

    await require_writer(user_id, workspace_id)
    folder = _get_in(workspace_id, folder_id)
    existing = brief_store.get_interview(user_id, workspace_id)
    if existing is not None and not existing.dropped:
        raise KnowledgeConflict(
            "a brief is already open in this Workspace; finish or drop it before starting another"
        )
    titles = [i.title for i in folder.items[-MAX_GOAL_CONTEXT_TITLES:]]
    turn = await brief_chat.open_interview(
        user_id,
        workspace_id,
        f"Start new work from the knowledge folder '{folder.name}'.",
        notes=[f"source: {t}" for t in titles],
    )
    state = brief_store.get_interview(user_id, workspace_id)
    opening, first_at = _interview_identity(state)
    pending_goal_link_store[_pending_key(user_id, workspace_id)] = {
        "folder_id": folder.id,
        "opening": opening,
        "opened_at": first_at,
        "recorded_at": _now(),
    }
    return {"folder_id": folder.id, "text": turn.text, "brief": turn.payload()}


def link_pending_goal(
    user_id: str, workspace_id: str, state: Any, goal_id: str | None
) -> dict | None:
    """Called by the brief commit report once a Goal is durable.

    Links only when the committed interview is the very one this module
    opened (same opening text and first-turn timestamp); any other interview
    discards the stale pending record. Never raises: the commit already
    happened and its report must not fail on a reference record.
    """
    try:
        key = _pending_key(user_id, workspace_id)
        pending = pending_goal_link_store.pop(key, None)
        if not isinstance(pending, dict) or not goal_id:
            return None
        if (pending.get("opening"), pending.get("opened_at")) != _interview_identity(state):
            return None
        folder = _load(str(pending.get("folder_id")))
        if folder is None or folder.workspace_id != workspace_id:
            return None
        with _lock:
            return _write_link(workspace_id, goal_id, folder.id, actor=user_id, via="brief_commit")
    except Exception:
        logger.exception("knowledge_pending_goal_link_failed")
        return None


# ---------------------------------------------------------------------------
# Home composition read
# ---------------------------------------------------------------------------


async def widget_view(user_id: str, workspace_id: str, folder_id: str) -> dict | None:
    """The bound Home widget's data: the folder summary and its newest items."""
    try:
        folder = await get_folder(user_id, workspace_id, folder_id)
    except KnowledgeError:
        return None
    data = summary(folder)
    data["items"] = [i.model_dump(mode="json") for i in reversed(folder.items[-10:])]
    return data


def reset_for_tests() -> None:
    for store in (folder_store, goal_link_store, pending_goal_link_store):
        for key in list(store.keys()):
            store.pop(key, None)
