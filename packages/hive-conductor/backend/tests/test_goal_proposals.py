"""D3: agent-proposed Goals (services/goal_proposals.py + routes + tool).

- the agent proposes; a human lists, accepts or rejects;
- accepting never writes a Goal: it opens the brief interview (seeded from
  the proposal, subject only) that the commit boundary finishes;
- a rejected fingerprint is never re-offered; the agent is capped at three
  proposals per Workspace per UTC day, rejections included;
- accept/reject need the commit boundary's administer decision and are
  registered in the permission policy.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import stores
from services import brief_store
from services import goal_proposals as svc


@pytest.fixture(autouse=True)
def _clean_proposals():
    svc._proposals.clear()
    for key in list(stores.brief_interviews.keys()):
        stores.brief_interviews.pop(key, None)
    yield
    svc._proposals.clear()
    for key in list(stores.brief_interviews.keys()):
        stores.brief_interviews.pop(key, None)


@pytest.fixture
def member(monkeypatch):
    """Every caller is a member; ``owners`` may decide."""
    from services import brief_commit, workspace_authority

    owners = {"owner-1"}

    async def _visible(user_id, workspace_id):
        return SimpleNamespace(id=workspace_id) if user_id != "stranger" else None

    async def _committer(user_id, workspace_id):
        if user_id not in owners:
            raise brief_commit.CommitNotAuthorized(workspace_id)

    monkeypatch.setattr(workspace_authority, "visible_view", _visible)
    monkeypatch.setattr(brief_commit, "require_committer", _committer)
    return owners


async def _propose(title="Launch the newsletter", desired="Weekly issue ships", **kw):
    return await svc.propose(
        kw.pop("user_id", "owner-1"),
        kw.pop("workspace_id", "ws-1"),
        agent_id="agent-ws-1",
        title=title,
        desired_state=desired,
        rationale=kw.pop("rationale", "Three readers asked for it"),
        **kw,
    )


async def test_proposal_is_recorded_with_agent_origin(member) -> None:
    result = await _propose(parent_goal_id="goal-root")
    proposal = result["proposal"]
    assert result["duplicate"] is False
    assert proposal["status"] == "pending"
    assert proposal["origin"] == {
        "kind": "agent",
        "principal_id": "agent-ws-1",
        "on_behalf_of": "owner-1",
    }
    assert proposal["parent_goal_id"] == "goal-root"
    listed = await svc.list_proposals("owner-1", "ws-1")
    assert [p["id"] for p in listed] == [proposal["id"]]


async def test_same_pending_proposal_is_a_duplicate_not_a_second_row(member) -> None:
    first = await _propose()
    again = await _propose(title="  launch THE newsletter ", desired="weekly issue   ships")
    assert again["duplicate"] is True
    assert again["proposal"]["id"] == first["proposal"]["id"]
    assert len(await svc.list_proposals("owner-1", "ws-1", status=None)) == 1


async def test_rejected_proposal_is_never_re_offered(member) -> None:
    first = await _propose()
    rejected = await svc.reject("owner-1", "ws-1", first["proposal"]["id"], reason="not now")
    assert rejected["status"] == "rejected"
    assert rejected["decision_reason"] == "not now"
    with pytest.raises(svc.ProposalRefused, match="rejected"):
        await _propose()
    # A genuinely different proposal is still allowed.
    other = await _propose(title="Run a reader survey")
    assert other["duplicate"] is False


async def test_daily_cap_counts_every_proposal_including_rejected(member) -> None:
    a = await _propose(title="One")
    await _propose(title="Two")
    await svc.reject("owner-1", "ws-1", a["proposal"]["id"])
    await _propose(title="Three")
    with pytest.raises(svc.ProposalRefused, match="daily limit"):
        await _propose(title="Four")
    # The cap is per Workspace.
    elsewhere = await _propose(title="Four", workspace_id="ws-2")
    assert elsewhere["duplicate"] is False


async def test_proposal_needs_title_desired_state_and_rationale(member) -> None:
    with pytest.raises(svc.ProposalRefused):
        await _propose(title="  ")
    with pytest.raises(svc.ProposalRefused):
        await _propose(desired="")
    with pytest.raises(svc.ProposalRefused):
        await _propose(rationale="")


async def test_accept_opens_the_brief_interview_and_writes_no_goal(member) -> None:
    proposal = (await _propose(parent_goal_id="goal-root"))["proposal"]
    accepted = await svc.accept("owner-1", "ws-1", proposal["id"])
    assert accepted["status"] == "accepted"
    assert accepted["decided_by"] == "owner-1"
    assert accepted["next_step"] == "brief_interview"
    interview = brief_store.get_interview("owner-1", "ws-1")
    assert interview is not None
    assert interview.script_id == "video_brief"
    # Only the subject is answered, from the proposal record — nothing else
    # is invented, so the commit gate still asks for the rest.
    assert set(interview.answers) == {"subject"}
    assert interview.answers["subject"].value == "Launch the newsletter"
    assert interview.answers["subject"].source == "record"
    assert any(proposal["id"] in note for note in interview.notes)
    assert any("Weekly issue ships" in note for note in interview.notes)
    assert any("goal-root" in note for note in interview.notes)
    # Accepting twice is a conflict, not a second interview.
    with pytest.raises(svc.ProposalConflict):
        await svc.accept("owner-1", "ws-1", proposal["id"])


async def test_accept_refuses_to_overwrite_an_open_interview(member) -> None:
    first = (await _propose(title="One"))["proposal"]
    second = (await _propose(title="Two"))["proposal"]
    await svc.accept("owner-1", "ws-1", first["id"])
    with pytest.raises(svc.ProposalConflict, match="already open"):
        await svc.accept("owner-1", "ws-1", second["id"])
    assert (await svc.list_proposals("owner-1", "ws-1"))[0]["id"] == second["id"]


async def test_deciding_requires_the_commit_boundary_authority(member) -> None:
    proposal = (await _propose())["proposal"]
    with pytest.raises(svc.ProposalNotAuthorized):
        await svc.accept("editor-1", "ws-1", proposal["id"])
    with pytest.raises(svc.ProposalNotAuthorized):
        await svc.reject("editor-1", "ws-1", proposal["id"])
    # Strangers get not-found, and a proposal is invisible from another Workspace.
    with pytest.raises(svc.ProposalNotFound):
        await svc.list_proposals("stranger", "ws-1")
    with pytest.raises(svc.ProposalNotFound):
        await svc.accept("owner-1", "ws-2", proposal["id"])
    assert (await svc.list_proposals("owner-1", "ws-1"))[0]["status"] == "pending"


def test_accept_and_reject_are_registered_in_the_permission_policy() -> None:
    from services.permission_policy import UI_MUTATIONS, permission_for_ui_action

    paths = {(op.method, op.path) for op in UI_MUTATIONS}
    base = "/v1/workspaces/{workspace_id}/goal-proposals/{proposal_id}"
    assert ("POST", f"{base}/accept") in paths
    assert ("POST", f"{base}/reject") in paths
    assert permission_for_ui_action("accept a goal proposal") == "workspaces.write"
    assert permission_for_ui_action("reject a goal proposal") == "workspaces.write"


# ---------------------------------------------------------------------------
# The agent tool
# ---------------------------------------------------------------------------


async def test_propose_goal_tool_resolves_the_agent_on_the_server(member, monkeypatch) -> None:
    from services import chat_completion, workspace_agent, workspace_authority

    async def _role(user_id, workspace_id):
        return "editor"

    async def _agent(workspace_id):
        return SimpleNamespace(id="agent-canonical")

    monkeypatch.setattr(workspace_authority, "member_role", _role)
    monkeypatch.setattr(workspace_agent, "resolve_workspace_agent", _agent)
    token = chat_completion._chat_workspace_id.set("ws-1")
    try:
        result = await chat_completion._tool_propose_goal(
            {
                "title": "Publish the FAQ",
                "desired_state": "FAQ page is live",
                "rationale": "Support keeps answering the same five questions",
                "agent_id": "model-chosen",  # ignored: not a tool argument
            },
            "owner-1",
            None,
        )
    finally:
        chat_completion._chat_workspace_id.reset(token)
    assert result["proposed"] is True, result
    stored = svc._proposals[result["proposal_id"]]
    assert stored["origin"]["principal_id"] == "agent-canonical"
    assert stored["workspace_id"] == "ws-1"


# ---------------------------------------------------------------------------
# HTTP surface
# ---------------------------------------------------------------------------


def _create_workspace(admin_client) -> str:
    r = admin_client.post(
        "/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": "Proposal WS"}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_routes_list_and_reject_for_the_owner(admin_client, authed_client) -> None:
    import asyncio

    ws = _create_workspace(admin_client)
    admin_id = admin_client.get("/v1/auth/whoami").json()["user"]["id"]
    result = asyncio.run(
        svc.propose(
            admin_id,
            ws,
            agent_id="agent-x",
            title="Ship docs",
            desired_state="Docs are live",
            rationale="Asked twice",
        )
    )
    pid = result["proposal"]["id"]

    listed = admin_client.get(f"/v1/workspaces/{ws}/goal-proposals")
    assert listed.status_code == 200, listed.text
    assert [p["id"] for p in listed.json()["proposals"]] == [pid]
    assert listed.json()["daily_cap"] == 3

    # A non-member gets the missing-workspace answer.
    assert authed_client.get(f"/v1/workspaces/{ws}/goal-proposals").status_code == 404

    rejected = admin_client.post(
        f"/v1/workspaces/{ws}/goal-proposals/{pid}/reject", json={"reason": "later"}
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["proposal"]["status"] == "rejected"
    again = admin_client.post(f"/v1/workspaces/{ws}/goal-proposals/{pid}/reject", json={})
    assert again.status_code == 409
    missing = admin_client.post(f"/v1/workspaces/{ws}/goal-proposals/nope/accept")
    assert missing.status_code == 404
    everything = admin_client.get(f"/v1/workspaces/{ws}/goal-proposals?status=all")
    assert everything.json()["proposals"][0]["status"] == "rejected"


def test_route_decisions_require_workspaces_write_elevation(admin_client, authed_client) -> None:
    ws = _create_workspace(admin_client)
    r = authed_client.post(f"/v1/workspaces/{ws}/goal-proposals/any/accept")
    assert r.status_code == 403
    assert "workspaces.write" in r.json()["detail"]


def test_route_accept_passes_the_real_administer_check(admin_client) -> None:
    import asyncio

    ws = _create_workspace(admin_client)
    admin_id = admin_client.get("/v1/auth/whoami").json()["user"]["id"]
    pid = asyncio.run(
        svc.propose(
            admin_id,
            ws,
            agent_id="agent-x",
            title="Grow the list",
            desired_state="500 subscribers",
            rationale="Momentum",
        )
    )["proposal"]["id"]
    r = admin_client.post(f"/v1/workspaces/{ws}/goal-proposals/{pid}/accept")
    assert r.status_code == 200, r.text
    assert r.json()["proposal"]["next_step"] == "brief_interview"
    interview = brief_store.get_interview(admin_id, ws)
    assert interview is not None
    assert interview.answers["subject"].value == "Grow the list"
