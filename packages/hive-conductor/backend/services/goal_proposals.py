"""Agent-proposed Goals: a proposal store in front of the brief commit boundary.

The Workspace Agent may *propose* a Goal (title, desired state, rationale, an
optional parent Goal); it never writes one. A human lists the Workspace's
proposals and accepts or rejects each:

- **Accept** hands the proposal to the one authorized Goal writer this product
  has, ``services.brief_commit``, by opening the brief interview for the
  accepting human, seeded from the proposal. The Goal exists only after that
  human confirms the interview in chat ("commit it"), which runs the commit
  boundary with its own revalidation and authorization. Nothing here writes a
  Goal, and nothing is invented to fill interview fields the proposal does
  not answer: the title is recorded as the subject (source ``record`` — it
  came from this proposal record, not from the person's own words), and the
  desired state, rationale and proposal id ride along as interview notes so
  the committed brief keeps the provenance.
- **Reject** is remembered: a later proposal with the same fingerprint
  (Workspace + parent + normalized title + normalized desired state) is
  refused instead of being re-offered.

The agent is capped at :data:`DAILY_PROPOSAL_CAP` proposals per Workspace per
UTC day, counted over every proposal created that day whatever its outcome,
so rejecting proposals does not refill the agent's budget.

Accept and reject are administer decisions (the same check the commit
boundary applies) and are registered in ``services.permission_policy``.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import stores

from maistro.agents.brief_interview import VIDEO_BRIEF_SCRIPT, BriefAnswer, BriefInterview
from maistro.agents.program_context import InterviewTurn
from services import brief_store, workspace_authority
from services.model_store import JsonStore

#: Service-owned durable store beside its only writer (#1046 cutover rule).
_proposals = stores.register_json_store(JsonStore("goal_proposals"))

#: Proposals the agent may create per Workspace per UTC day.
DAILY_PROPOSAL_CAP = 3

_TITLE_MAX = 200
_TEXT_MAX = 2000

PROPOSAL_STATUSES: tuple[str, ...] = ("pending", "accepted", "rejected")

_propose_lock = asyncio.Lock()


class ProposalError(Exception):
    """Base class; the route and tool layers map subclasses onto answers."""


class ProposalNotFound(ProposalError):
    """No such proposal in this Workspace, or the caller may not know of it."""


class ProposalNotAuthorized(ProposalError):
    """The caller can see the proposal but may not decide it."""


class ProposalConflict(ProposalError):
    """The decision cannot apply in the current state (already decided, or an
    open brief interview would be overwritten)."""


class ProposalRefused(ProposalError):
    """The agent's proposal was refused: malformed, previously rejected, or
    over the daily cap."""


def _now() -> datetime:
    return datetime.now(UTC)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def fingerprint(
    workspace_id: str, title: str, desired_state: str, parent_goal_id: str | None
) -> str:
    """Stable identity of "the same proposal" for rejection memory."""
    body = "\x1f".join(
        (workspace_id, parent_goal_id or "", _normalize(title), _normalize(desired_state))
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _records(workspace_id: str) -> list[dict[str, Any]]:
    return [
        dict(record)
        for record in _proposals.values()
        if isinstance(record, dict) and record.get("workspace_id") == workspace_id
    ]


def _get(workspace_id: str, proposal_id: str) -> dict[str, Any] | None:
    record = _proposals.get(proposal_id)
    if not isinstance(record, dict) or record.get("workspace_id") != workspace_id:
        return None
    return dict(record)


async def _require_member(user_id: str, workspace_id: str) -> None:
    if not user_id or await workspace_authority.visible_view(user_id, workspace_id) is None:
        raise ProposalNotFound("workspace not found")


async def _require_decider(user_id: str, workspace_id: str) -> None:
    from services.brief_commit import CommitNotAuthorized, require_committer

    try:
        await require_committer(user_id, workspace_id)
    except CommitNotAuthorized:
        raise ProposalNotAuthorized(
            "only a Workspace owner can accept or reject a goal proposal"
        ) from None


def _clean(value: Any, field: str, limit: int, *, required: bool) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ProposalRefused(f"a goal proposal needs a {field}")
    if len(text) > limit:
        raise ProposalRefused(f"{field} is too long (max {limit} characters)")
    return text


async def propose(
    user_id: str,
    workspace_id: str,
    *,
    agent_id: str,
    title: Any,
    desired_state: Any,
    rationale: Any,
    parent_goal_id: str | None = None,
) -> dict[str, Any]:
    """Record one agent proposal; returns ``{"proposal": ..., "duplicate": bool}``.

    ``user_id`` is the human whose turn the agent is acting in (membership is
    checked against them); ``agent_id`` is the Workspace Agent, resolved by
    the caller on the server — never a model argument.
    """
    await _require_member(user_id, workspace_id)
    clean_title = _clean(title, "title", _TITLE_MAX, required=True)
    clean_desired = _clean(desired_state, "desired state", _TEXT_MAX, required=True)
    clean_rationale = _clean(rationale, "rationale", _TEXT_MAX, required=True)
    parent = (parent_goal_id or "").strip() or None
    fp = fingerprint(workspace_id, clean_title, clean_desired, parent)

    async with _propose_lock:
        existing = _records(workspace_id)
        for record in existing:
            if record.get("fingerprint") != fp:
                continue
            status = record.get("status")
            if status == "rejected":
                raise ProposalRefused(
                    "this goal was proposed before and rejected; it will not be re-offered"
                )
            if status == "accepted":
                raise ProposalRefused("this goal was proposed before and already accepted")
            return {"proposal": record, "duplicate": True}
        today = _now().date().isoformat()
        made_today = sum(1 for r in existing if str(r.get("created_at", "")).startswith(today))
        if made_today >= DAILY_PROPOSAL_CAP:
            raise ProposalRefused(
                f"daily limit reached: at most {DAILY_PROPOSAL_CAP} goal proposals "
                "per Workspace per day"
            )
        now = _now().isoformat()
        record = {
            "id": str(uuid4()),
            "workspace_id": workspace_id,
            "title": clean_title,
            "desired_state": clean_desired,
            "rationale": clean_rationale,
            "parent_goal_id": parent,
            "fingerprint": fp,
            "status": "pending",
            "origin": {"kind": "agent", "principal_id": agent_id, "on_behalf_of": user_id},
            "created_at": now,
            "decided_by": None,
            "decided_at": None,
            "decision_reason": None,
            "next_step": None,
        }
        _proposals[record["id"]] = record
    return {"proposal": record, "duplicate": False}


async def list_proposals(
    user_id: str, workspace_id: str, *, status: str | None = "pending"
) -> list[dict[str, Any]]:
    """The Workspace's proposals, oldest first; ``status=None`` lists all."""
    await _require_member(user_id, workspace_id)
    if status is not None and status not in PROPOSAL_STATUSES:
        raise ProposalRefused(f"unknown proposal status: {status}")
    rows = [r for r in _records(workspace_id) if status is None or r.get("status") == status]
    rows.sort(key=lambda r: str(r.get("created_at", "")))
    return rows


def _seeded_interview(record: dict[str, Any]) -> BriefInterview:
    """The brief interview the accepting human continues in chat.

    Only the subject is answered (from this record); every other required
    field is left for the person, so the commit gate still asks for it."""
    at = _now().isoformat()
    opening = f"Accepted goal proposal: {record['title']}"
    return BriefInterview(
        script_id=VIDEO_BRIEF_SCRIPT.id,
        opening=opening,
        answers={"subject": BriefAnswer(value=record["title"], source="record")},
        notes=[
            f"desired state (agent proposal): {record['desired_state']}",
            f"agent rationale: {record['rationale']}",
            f"goal proposal: {record['id']}",
            *(
                [f"proposed parent goal: {record['parent_goal_id']}"]
                if record.get("parent_goal_id")
                else []
            ),
        ],
        transcript=[InterviewTurn(role="user", text=opening, at=at)],
        updated_at=at,
    )


async def accept(user_id: str, workspace_id: str, proposal_id: str) -> dict[str, Any]:
    """Accept: start the brief interview the commit boundary finishes."""
    await _require_member(user_id, workspace_id)
    record = _get(workspace_id, proposal_id)
    if record is None:
        raise ProposalNotFound("goal proposal not found")
    await _require_decider(user_id, workspace_id)
    if record.get("status") != "pending":
        raise ProposalConflict(f"this proposal was already {record.get('status')}")
    open_interview = brief_store.get_interview(user_id, workspace_id)
    if open_interview is not None and not open_interview.dropped:
        raise ProposalConflict(
            "a brief interview is already open in this Workspace; finish or drop it first"
        )
    brief_store.save_interview(user_id, workspace_id, _seeded_interview(record))
    record.update(
        status="accepted",
        decided_by=user_id,
        decided_at=_now().isoformat(),
        next_step="brief_interview",
    )
    _proposals[proposal_id] = record
    return record


async def reject(
    user_id: str, workspace_id: str, proposal_id: str, *, reason: str | None = None
) -> dict[str, Any]:
    """Reject and remember the fingerprint so it is not re-offered."""
    await _require_member(user_id, workspace_id)
    record = _get(workspace_id, proposal_id)
    if record is None:
        raise ProposalNotFound("goal proposal not found")
    await _require_decider(user_id, workspace_id)
    if record.get("status") != "pending":
        raise ProposalConflict(f"this proposal was already {record.get('status')}")
    record.update(
        status="rejected",
        decided_by=user_id,
        decided_at=_now().isoformat(),
        decision_reason=(reason or "").strip()[:_TEXT_MAX] or None,
    )
    _proposals[proposal_id] = record
    return record
