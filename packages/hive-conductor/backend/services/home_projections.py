"""Workspace Home projections: read-time compact views over canonical services (#1048).

Same shape of contract as Workspace Attention (#1049): **a read-time projection
over canonical sources.** Nothing here is persisted except one kind of
preference (adaptive dismissals), and nothing here transitions anything. Each
section names the canonical service that owns its resources; an item's
`resource_id` is that service's own id and its `href` opens the owning full
surface, so selecting a compact projection never changes the underlying
resource identity and no second id is ever minted for showing the same
Goal/backlog item/run/chat session twice.

Sections answer honestly when their service has nothing or cannot answer:
`status` is `ok`, `empty` or `unavailable` — never fabricated content. A
design service that is not open, or a canonical read that raises, reads as
`unavailable` with a reason, which is the state the issue asks for instead of
a plausible-looking zero.

The adaptive half is deterministic on purpose in this slice: candidates come
from the same canonical evidence (blocked backlog work, failed runs), each
carrying an `explain` line built from that evidence — not an engagement feed,
and no external content fetch. Dismissals are recorded backend-side (this
module's own durable store, registered through `stores.register_json_store`),
so "show me less of this" is a durable preference the API and the Workspace
Agent share, not client-only state.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any

import stores

from services import workspace_authority
from services.model_store import JsonStore

logger = logging.getLogger("hive.home")

#: Per-section item cap. A miniature surface shows the head of a list; the
#: full surface owns the scroll.
PROJECTION_LIMIT = 6

#: Run summaries are fetched across the caller's authorized universe and then
#: narrowed to the requested Workspace, so fetch a window wider than the cap:
#: capping first would let a burst of foreign runs blank out this section.
_RUN_WINDOW = 50

DISMISSALS_STORE = "home_adaptive_dismissals"

#: The durable dismissal store, owned by this service rather than `stores.py`:
#: every `stores.py` store is a row in the cutover retirement ledger (#1046)
#: and a retiring surface may not gain consumers, so durable state added by
#: #1048 lives beside the only code that writes it, while
#: `stores.register_json_store` keeps the persistence wiring centralized.
dismissal_store: JsonStore = stores.register_json_store(JsonStore(DISMISSALS_STORE))


class WorkspaceNotVisible(LookupError):
    """The caller is not a member of this Workspace, or it does not exist."""


# ---------------------------------------------------------------------------
# Adaptive dismissals — the one thing this module persists, and it is a
# preference, not a domain object.
# ---------------------------------------------------------------------------


def _dismissal_key(workspace_id: str, item_type: str, item_id: str) -> str:
    return f"{workspace_id}:{item_type}:{item_id}"


def record_dismissal(
    workspace_id: str, item_type: str, item_id: str, *, actor: str
) -> dict[str, Any]:
    """Record "not this" for one adaptive candidate. Durable, counted, attributed.

    The key is the candidate's canonical identity, so dismissing a Goal's
    suggestion dismisses that suggestion everywhere it would surface in this
    Workspace — and, because the key is namespaced by Workspace, never touches
    what another Workspace's Home would show.
    """
    if not item_type or not item_id:
        raise ValueError("an adaptive dismissal names the item type and id it dismisses")
    store = dismissal_store
    key = _dismissal_key(workspace_id, item_type, item_id)
    now = datetime.now(UTC)
    prior = store.get(key)
    prior_count = int(prior.get("count", 0)) if isinstance(prior, dict) else 0
    prior_first = prior.get("first_at") if isinstance(prior, dict) else None
    record = {
        "workspace_id": workspace_id,
        "item_type": item_type,
        "item_id": item_id,
        "count": prior_count + 1,
        "first_at": prior_first or now.isoformat(),
        "last_at": now.isoformat(),
        "dismissed_by": actor,
    }
    store[key] = record
    return record


def dismissal_counts(workspace_id: str) -> dict[str, int]:
    """Dismissal counts for this Workspace, keyed `item_type:item_id`."""
    prefix = f"{workspace_id}:"
    counts: dict[str, int] = {}
    for key, record in dismissal_store.items():
        if not key.startswith(prefix) or not isinstance(record, dict):
            continue
        counts[key.removeprefix(prefix)] = int(record.get("count", 1))
    return counts


# ---------------------------------------------------------------------------
# Section reads — each one the canonical service's own answer
# ---------------------------------------------------------------------------


def _item(resource_type: str, resource_id: str, title: str, href: str, updated_at: Any) -> dict:
    return {
        "resource_type": resource_type,
        "resource_id": resource_id,
        "title": title,
        "href": href,
        "updated_at": updated_at.isoformat() if hasattr(updated_at, "isoformat") else updated_at,
    }


def _section(kind: str, items: list[dict] | None, *, reason: str | None = None) -> dict:
    """`ok`, `empty` or `unavailable` — never a fabricated row."""
    if reason is not None:
        return {"kind": kind, "status": "unavailable", "items": [], "reason": reason}
    return {"kind": kind, "status": "ok" if items else "empty", "items": items or []}


async def _goal_items(user_id: str, workspace_id: str) -> list[dict]:
    """Home Goals section reads the #65 Goal inspection projection — never
    the retiring `missions` store (#1046). Empty is honest; failures surface
    as `unavailable` via `_resolve`.
    """
    from services import goal_inspection

    views = await goal_inspection.list_goal_views(
        user_id, limit=PROJECTION_LIMIT, workspace_id=workspace_id
    )
    out: list[dict] = []
    for view in views:
        goal_id = str(view.get("goal_id") or "")
        if not goal_id:
            continue
        # A Goal has no title field. Its readable name is the desired state
        # its owner recorded on the latest revision; with none recorded the
        # id names it. A status (goal_state, execution disposition) is never
        # promoted into a title — that would present a state as a name.
        desired = view.get("desired_state")
        title = desired.strip() if isinstance(desired, str) and desired.strip() else goal_id
        runs = view.get("runs") if isinstance(view.get("runs"), list) else []
        latest = max(
            (float(r.get("started_at") or 0) for r in runs if isinstance(r, dict)),
            default=0.0,
        )
        out.append(
            _item(
                "goal",
                goal_id,
                title,
                f"/goals?goal={goal_id}",
                latest or None,
            )
        )
    return out


async def _backlog_items(user_id: str, workspace_id: str) -> list[dict]:
    from services import backlog as backlog_service

    items = await backlog_service.list_items(user_id, workspace_id=workspace_id)
    return [
        _item("backlog_item", item.id, item.title, f"/backlog?item={item.id}", item.updated_at)
        for item in items[:PROJECTION_LIMIT]
    ]


async def _run_items(user_id: str, workspace_id: str) -> list[dict]:
    from services import dag_run_inspection

    summaries = await dag_run_inspection.list_visible_runs(user_id, limit=_RUN_WINDOW)
    out: list[dict] = []
    for summary in summaries:
        if str(summary.get("workspace_id") or "") != workspace_id:
            continue
        run_id = str(summary.get("id") or "")
        if not run_id:
            continue
        out.append(
            _item(
                "run",
                run_id,
                str(summary.get("dag_id") or run_id),
                f"/dag-runs?run={run_id}",
                summary.get("started_at"),
            )
        )
    return out[:PROJECTION_LIMIT]


async def _chat_sessions(user_id: str, workspace_id: str) -> list[dict]:
    """Home chat section reads #1822 conversation_sessions, not legacy chat_sessions.

    Titles prefer the first non-empty user turn in SessionStore (same UX as the
    prior OwnedStore projection); metadata title is the fallback when the
    transcript is empty.
    """
    from services import conversation_sessions

    records = await conversation_sessions.list_for(user_id, workspace_id)

    def _title(record: Any, history: list[dict[str, str]]) -> str:
        for entry in history:
            content = entry.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()[:80]
        return str(getattr(record, "title", "") or "chat session")

    out: list[dict] = []
    for record in records[:PROJECTION_LIMIT]:
        _rec, history = await conversation_sessions.get(user_id, record.session_id)
        out.append(
            _item(
                "chat_session",
                record.session_id,
                _title(record, history),
                f"/chat?session={record.session_id}",
                record.updated_at,
            )
        )
    return out


def _design() -> tuple[list[dict], str | None]:
    """The design surface's one honest answer, or why it cannot answer.

    `DesignServiceStatus.to_dict()` publishes `ready` plus the recorded
    `cause` — those are the keys the canonical status actually carries, so
    those are the keys this read consumes: a ready service is projectable,
    and an unready one names its cause instead of fabricating a miniature.
    """
    from services import design_service

    try:
        status = design_service.get_design_status()
    except Exception as exc:
        return [], f"design service status unavailable: {type(exc).__name__}"
    info = status.to_dict() if hasattr(status, "to_dict") else dict(status)
    if not info.get("ready", False):
        cause = info.get("cause")
        return [], f"design service is not available: {cause}" if cause else (
            "design service is not available"
        )
    return [_item("design_surface", "design-studio", "Design Studio", "/design-studio", None)], None


async def _attention_items(user_id: str, workspace_id: str) -> list[dict]:
    from services import attention as attention_service

    body = await attention_service.list_attention(user_id, workspace_id, now=datetime.now(UTC))
    if body is None:
        return []
    out: list[dict] = []
    for entry in body.get("items", [])[:PROJECTION_LIMIT]:
        source_id = str(entry.get("source_id") or "")
        if not source_id:
            continue
        out.append(
            _item(
                "attention_item",
                source_id,
                str(entry.get("reason") or entry.get("attention_class") or "needs attention"),
                str(entry.get("answer_href") or "/attention"),
                entry.get("created_at"),
            )
        )
    return out


async def _knowledge_items(user_id: str, workspace_id: str) -> list[dict]:
    """Home Knowledge section: the Workspace's folders, newest first."""
    from services import knowledge_folders

    folders = await knowledge_folders.list_folders(user_id, workspace_id)
    return [
        _item(
            "knowledge_folder",
            f.id,
            f"{f.name} ({len(f.items)})",
            f"/know?folder={f.id}",
            f.updated_at,
        )
        for f in folders[:PROJECTION_LIMIT]
    ]


async def _resolve(section: str, coro: Awaitable[list[dict]]) -> dict:
    """One section's read. A failure is that section's `unavailable`, never a
    failed response for all of Home and never a stand-in row."""
    try:
        return _section(section, await coro)
    except Exception as exc:
        logger.warning("home projection section %r failed: %s", section, exc)
        return _section(section, [], reason=f"{type(exc).__name__} while reading {section}")


async def list_projections(user_id: str, workspace_id: str) -> dict[str, Any]:
    """Every Home section, read from its canonical service at call time.

    Raises `WorkspaceNotVisible` when the caller is not a member: the
    projections are membership-scoped like every other Workspace read, and the
    refusal happens before any section is computed.
    """
    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        raise WorkspaceNotVisible(workspace_id)

    design_items, design_reason = _design()

    sections = await asyncio.gather(
        _resolve("goals", _goal_items(user_id, workspace_id)),
        _resolve("backlog", _backlog_items(user_id, workspace_id)),
        _resolve("runs", _run_items(user_id, workspace_id)),
        _resolve("chat", _chat_sessions(user_id, workspace_id)),
        _resolve("design", asyncio.sleep(0, result=design_items))
        if design_reason is None
        else _unavailable("design", design_reason),
        _resolve("attention", _attention_items(user_id, workspace_id)),
        _resolve("knowledge", _knowledge_items(user_id, workspace_id)),
    )

    return {
        "workspace_id": workspace_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "sections": list(sections),
        "dismissed": dismissal_counts(workspace_id),
    }


async def _unavailable(section: str, reason: str) -> dict:
    return _section(section, [], reason=reason)


# ---------------------------------------------------------------------------
# Adaptive candidates — deterministic, explainable, dismissible
# ---------------------------------------------------------------------------


def _backlog_candidate(item: Any) -> dict[str, Any]:
    """One backlog item's adaptive case, from its own state."""
    if item.status == "blocked":
        return {
            "key": f"backlog_item:{item.id}",
            "item_type": "backlog_item",
            "resource_id": item.id,
            "title": item.title,
            "explain": f"blocked in this Workspace's backlog (priority {item.priority})",
            "href": f"/backlog?item={item.id}",
        }
    # `BacklogItem.priority` is an int, 1 = highest (models/backlog.py), so the
    # critical case is the integer comparison — a string literal here could
    # never match and the candidate would be unreachable.
    if item.priority == 1:
        return {
            "key": f"backlog_item:{item.id}",
            "item_type": "backlog_item",
            "resource_id": item.id,
            "title": item.title,
            "explain": "critical-priority item in this Workspace's backlog",
            "href": f"/backlog?item={item.id}",
        }
    return {}


async def _collect_backlog_candidates(user_id: str, workspace_id: str) -> list[dict[str, Any]]:
    from services import backlog as backlog_service

    try:
        items = await backlog_service.list_items(user_id, workspace_id=workspace_id)
    except Exception as exc:
        logger.warning("adaptive backlog candidates unavailable: %s", exc)
        return []
    return [c for c in (_backlog_candidate(item) for item in items) if c]


async def _collect_run_candidates(user_id: str, workspace_id: str) -> list[dict[str, Any]]:
    """A failed run is a usefulness candidate: the user will want to know."""
    from services import dag_run_inspection

    try:
        summaries = await dag_run_inspection.list_visible_runs(user_id, limit=_RUN_WINDOW)
    except Exception as exc:
        logger.warning("adaptive run candidates unavailable: %s", exc)
        return []
    candidates: list[dict[str, Any]] = []
    for summary in summaries:
        if str(summary.get("workspace_id") or "") != workspace_id:
            continue
        run_id = str(summary.get("id") or "")
        if run_id and str(summary.get("status") or "") == "failed":
            candidates.append(
                {
                    "key": f"run:{run_id}",
                    "item_type": "run",
                    "resource_id": run_id,
                    "title": str(summary.get("dag_id") or run_id),
                    "explain": "this run failed; open it to see what failed",
                    "href": f"/dag-runs?run={run_id}",
                }
            )
    return candidates


async def _collect_discovery_candidates(user_id: str, workspace_id: str) -> list[dict[str, Any]]:
    """Curated discoveries as unpinned Home candidates (#1051).

    The intentionally small surfaced set — the discovery service already
    caps it against the cycle's candidate count — each carrying the
    inspectable `explain` evidence the curator recorded, so "why are you
    showing me this?" is answerable without exposing hidden reasoning.
    """
    from services import discovery as discovery_service

    try:
        body = await discovery_service.surfaced_items(user_id, workspace_id)
    except Exception as exc:
        logger.warning("adaptive discovery candidates unavailable: %s", exc)
        return []
    candidates: list[dict[str, Any]] = []
    for row in body.get("items", []):
        if not isinstance(row, dict):
            continue
        fingerprint = str(row.get("fingerprint") or "")
        if not fingerprint:
            continue
        title = str(row.get("title") or "")[:120]
        candidates.append(
            {
                "key": f"discovery_item:{fingerprint}",
                "item_type": "discovery_item",
                "resource_id": fingerprint,
                "title": title,
                "explain": str(row.get("explain") or "discovered for this Workspace"),
                "href": str(row.get("url") or "") or "/home",
            }
        )
    return candidates


async def adaptive_items(user_id: str, workspace_id: str) -> dict[str, Any]:
    """What the unpinned space could show now, with the evidence for each choice.

    Deterministic internal evidence only in this slice: each candidate names
    the canonical item it would project and a one-line `explain` derived from
    that item's actual state (blocked, failed). Selecting is usefulness-first
    by construction — there is no time-on-screen term to optimize. Dismissed
    candidates are excluded and their dismissal counts reported, so negative
    reinforcement is visible to whichever caller applies it (route or
    Workspace Agent tool alike).
    """
    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        raise WorkspaceNotVisible(workspace_id)

    backlog_candidates, run_candidates, discovery_candidates = await asyncio.gather(
        _collect_backlog_candidates(user_id, workspace_id),
        _collect_run_candidates(user_id, workspace_id),
        _collect_discovery_candidates(user_id, workspace_id),
    )
    counts = dismissal_counts(workspace_id)
    candidates = sorted(
        (
            c
            for c in [*backlog_candidates, *run_candidates, *discovery_candidates]
            if c["key"] not in counts
        ),
        key=lambda c: c["key"],
    )
    return {
        "workspace_id": workspace_id,
        "candidates": candidates,
        "dismissed": counts,
    }


# ---------------------------------------------------------------------------
# Bound widget-instance data (#2554) — one named canonical read per type
# ---------------------------------------------------------------------------


async def _goal_widget(user_id: str, workspace_id: str, resource_id: str) -> dict | None:
    from services import goal_inspection

    return await goal_inspection.goal_view(user_id, resource_id, workspace_id=workspace_id)


async def _backlog_item_widget(user_id: str, workspace_id: str, resource_id: str) -> dict | None:
    from services import backlog as backlog_service

    try:
        detail = await backlog_service.get_detail(user_id, resource_id)
    except backlog_service.BacklogNotFoundError:
        return None
    if str(detail.get("item", {}).get("workspace_id") or "") != workspace_id:
        # get_detail only checks visibility in the item's own Workspace, so an
        # item from another Workspace (or a personal item, which has none) the
        # caller happens to see would otherwise come back `ok`. The widget is
        # bound to this Workspace, so the answer is the same refusal a foreign
        # id gets, matching the run reader below.
        return None
    return detail


async def _run_widget(user_id: str, workspace_id: str, resource_id: str) -> dict | None:
    from services import dag_run_inspection

    detail = await dag_run_inspection.visible_run_detail(user_id, resource_id)
    if detail is None:
        return None
    if str(detail.get("workspace_id") or "") != workspace_id:
        # A run the caller can see in another Workspace is not this
        # Workspace's widget's content; the answer is the same refusal a
        # foreign id gets, so the route is not a cross-Workspace oracle.
        return None
    return detail


async def _knowledge_folder_widget(
    user_id: str, workspace_id: str, resource_id: str
) -> dict | None:
    from services import knowledge_folders

    return await knowledge_folders.widget_view(user_id, workspace_id, resource_id)


#: The closed dispatch table. A widget instance binds a canonical resource
#: TYPE, and this table — not a URL from the instance's config, not a
#: model-selected endpoint — decides which canonical service answers. Adding
#: a type means adding one named reader that already exists; there is no
#: path here that can reach an arbitrary destination.
_WIDGET_READERS = {
    "goal": _goal_widget,
    "backlog_item": _backlog_item_widget,
    "run": _run_widget,
    "knowledge_folder": _knowledge_folder_widget,
}


async def widget_data(
    user_id: str,
    workspace_id: str,
    *,
    resource_type: str,
    resource_id: str,
) -> dict[str, Any]:
    """One bound widget instance's data, read from its canonical service.

    Statuses are honest and closed:

    - `ok` — the canonical read answered; the payload is that answer, shaped
      by the owning service, never re-shaped into plausibility here;
    - `denied` — the canonical read refused (missing, foreign, or beyond the
      caller's boundary answer identically, the #1174 no-oracle shape), or
      the caller is not a member of this Workspace;
    - `unavailable` — the owning service raised; the reason names the
      exception kind only, the way every other projection here does;
    - `unsupported` — no compact read exists for that resource type yet
      (#2555 extracts those widgets); honest, not a stand-in row.

    Membership is checked before any read, like `list_projections`.
    """
    if await workspace_authority.visible_view(user_id, workspace_id) is None:
        return {
            "workspace_id": workspace_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "status": "denied",
            "reason": "missing or not visible to this caller",
            "data": None,
        }
    reader = _WIDGET_READERS.get(resource_type)
    if reader is None:
        return {
            "workspace_id": workspace_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "status": "unsupported",
            "reason": f"no compact read for resource_type {resource_type!r} yet",
            "data": None,
        }
    try:
        data = await reader(user_id, workspace_id, resource_id)
    except PermissionError:
        data = None
    except LookupError:
        data = None
    except Exception as exc:
        logger.warning("widget data %s/%s failed: %s", resource_type, resource_id, exc)
        return {
            "workspace_id": workspace_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "status": "unavailable",
            "reason": f"{type(exc).__name__} while reading {resource_type}",
            "data": None,
        }
    if data is None:
        return {
            "workspace_id": workspace_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "status": "denied",
            "reason": "missing or not visible to this caller",
            "data": None,
        }
    return {
        "workspace_id": workspace_id,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "status": "ok",
        "reason": None,
        "data": data,
    }
