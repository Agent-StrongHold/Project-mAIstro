"""Interaction management over the canonical HITL state (#2722 A9).

Driven over HTTP against the app's own durable store, like the HITL door
suite. The property under test: pending/answered interactions, delivery
status, deadlines, reminders, and reviewer reassignment are all projections
or canonical writes over the ONE durable pause state — never a second store,
and an external response moves Attention because Attention derives from the
same state.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from services.workspace_authority import create_workspace

from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


@pytest.fixture
def canonical_store(monkeypatch: pytest.MonkeyPatch):
    """One durable store behind both accessors — the shared-state property.

    The HITL door resolves `get_canonical_run_store`; the interaction
    projection and Attention resolve `get_run_store`. Both names must return
    the same store or the "same canonical state as the graph inspector"
    contract is a slogan, and this fixture makes a split fail every test here.
    """
    from services import dag_agents

    from maistro.graph.durable_runs import InMemoryDurableRunStore

    store = InMemoryDurableRunStore()
    monkeypatch.setattr(dag_agents, "get_run_store", lambda: store)
    monkeypatch.setattr(dag_agents, "get_canonical_run_store", lambda: store)
    return store


def _paused_node_run(run_id: str, node_id: str, ordinal: int) -> NodeRun:
    node_run = NodeRun(run_id=run_id, node_id=node_id, ordinal=ordinal)
    node_run = transition_node_run(node_run, RunStatus.QUEUED)
    node_run = transition_node_run(node_run, RunStatus.RUNNING)
    return transition_node_run(node_run, RunStatus.PAUSED)


def _paused_record(
    run_id: str,
    *,
    workspace_id: str,
    project_id: str,
    reviewer_id: str | None = None,
    deadline: datetime | None = None,
    extra_pause_metadata: dict[str, Any] | None = None,
    node_type: str = "human.ask_question",
) -> Any:
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="interaction",
        nodes=[Node(node_id="ask", node_type=node_type)],
    )
    run = Run(
        run_id=run_id,
        workspace_id=workspace_id,
        project_id=project_id,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    for status in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.PAUSED):
        run = transition_run(run, status)
    pause_metadata: dict[str, Any] = {
        "question": "Ship it?",
        "paused_reason": "awaiting_human_answer",
    }
    if reviewer_id is not None:
        pause_metadata["reviewer_id"] = reviewer_id
    pause_metadata.update(extra_pause_metadata or {})
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=("ask",),
        blackboard_snapshot={},
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {
                "ask": {
                    "kind": "hitl",
                    "metadata": pause_metadata,
                    "resume_at": deadline.isoformat() if deadline else None,
                }
            },
        },
    )
    return DurableRunRecord(
        run=run,
        graph_state=state,
        node_runs=(_paused_node_run(run_id, "ask", 1),),
        version=1,
    )


@pytest.fixture
def seed(canonical_store, admin_client):
    """Seed one workspace + pending interaction per call, cleaned up after."""
    from services.workspace_authority import canonical_store_for_tests

    store = canonical_store
    created: list[tuple[str, str]] = []

    async def _seed(run_id: str, **kwargs: Any) -> tuple[str, str]:
        workspace = await create_workspace(
            creator_user_id="admin",
            name=f"Interactions-{run_id}",
            persona_template_id="default",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
        root = await canonical_store_for_tests().project_store.root_for_workspace(workspace.id)
        await store.create(
            _paused_record(run_id, workspace_id=workspace.id, project_id=root.project_id, **kwargs)
        )
        created.append((workspace.id, run_id))
        return workspace.id, root.project_id

    yield _seed
    for _workspace_id, run_id in created:
        store._rows.pop(run_id, None)


def _client_for(username: str) -> TestClient:
    """A real second principal with the coarse route permission, elevated."""
    import stores
    from main import app

    stores.users[username] = stores.users["user"].model_copy(
        update={"id": username, "username": username, "permissions": ["dags.write"]}
    )
    client = TestClient(app)
    login = client.post("/v1/auth/login", json={"username": username, "password": "testpass"})
    assert login.status_code == 200
    elevated = client.post(
        "/v1/auth/elevate",
        json={"password": "testpass", "permissions": ["dags.write"], "task_id": f"{username}-task"},
    )
    assert elevated.status_code == 200
    return client


def _drop_user(username: str) -> None:
    import stores

    stores.users.pop(username, None)


async def test_interactions_are_project_scoped_and_derived_from_canonical_state(
    canonical_store, seed, admin_client
) -> None:
    ws_a, project_a = await seed("inter-scope-a")
    ws_b, _project_b = await seed("inter-scope-b")

    body = admin_client.get(
        f"/v1/workspaces/{ws_a}/interactions", params={"project_id": project_a}
    ).json()

    assert body["workspace_id"] == ws_a
    assert [item["interaction_id"] for item in body["items"]] == ["inter-scope-a/ask"]
    item = body["items"][0]
    assert item["status"] == "pending"
    assert item["project_id"] == project_a
    assert item["payload"]["question"] == "Ship it?"
    # Honest delivery: nothing wrote a delivery block, so the projection
    # states that instead of inventing channel or attempt evidence.
    assert item["delivery"] is None
    assert item["delivery_status"] == "not_stated"
    assert item["answer_href"] == "/v1/hitl/inter-scope-a/ask/answer"
    assert item["remind_href"] == f"/v1/workspaces/{ws_a}/interactions/inter-scope-a/ask/remind"
    assert item["reassign_href"] == "/v1/hitl/inter-scope-a/ask/reassign"
    assert item["cancel_href"] == "/v1/hitl/inter-scope-a/ask/cancel"
    assert body["counts_by_status"] == {"pending": 1}

    # A selector, never a grant: Project B's id cannot pull Workspace A's rows,
    # and another Workspace's interactions are not in this Workspace's page.
    other = admin_client.get(
        f"/v1/workspaces/{ws_a}/interactions", params={"project_id": _project_b_of(canonical_store)}
    )
    assert other.status_code == 404
    ws_b_body = admin_client.get(f"/v1/workspaces/{ws_b}/interactions").json()
    assert [item["interaction_id"] for item in ws_b_body["items"]] == ["inter-scope-b/ask"]


def _project_b_of(store) -> str:
    """The root Project id of the last seeded record (same name in both)."""
    record = store._rows["inter-scope-b"]
    return record.run.project_id


async def test_delivery_status_is_derived_from_canonical_pause_metadata(
    canonical_store, seed, admin_client
) -> None:
    ws, project = await seed(
        "inter-delivered",
        extra_pause_metadata={
            "delivery": {"channel": "email", "status": "sent", "provider_message_id": "pm-1"}
        },
    )

    body = admin_client.get(
        f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
    ).json()

    item = body["items"][0]
    assert item["delivery_status"] == "sent"
    assert item["delivery"] == {"channel": "email", "status": "sent", "provider_message_id": "pm-1"}
    # The reviewer binding rides the same pause metadata when present.
    ws_bound, project_bound = await seed("inter-bound", reviewer_id="some-reviewer")
    bound = admin_client.get(
        f"/v1/workspaces/{ws_bound}/interactions", params={"project_id": project_bound}
    ).json()
    assert bound["items"][0]["recipient"] == {"reviewer_id": "some-reviewer"}
    # The un-annotated interaction in the other Workspace has no binding to show.
    assert ws != ws_bound


async def test_reminders_are_idempotent_inside_the_dedupe_window(
    canonical_store, seed, admin_client
) -> None:
    ws, project = await seed("inter-remind")
    remind_path = f"/v1/workspaces/{ws}/interactions/inter-remind/ask/remind"

    first = admin_client.post(remind_path, params={"project_id": project})
    assert first.status_code == 200, first.text
    assert first.json()["generation"] == 1
    assert first.json()["deduplicated"] is False
    assert first.json()["occurrences"] == 1

    # A repeated request (double-click, retrying client) is the SAME logical
    # reminder: same generation, collapsed occurrences, honest dedup flag.
    second = admin_client.post(remind_path, params={"project_id": project}).json()
    assert second["generation"] == 1
    assert second["deduplicated"] is True
    assert second["occurrences"] == 2

    # The projection discloses the same evidence, never more.
    body = admin_client.get(
        f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
    ).json()
    assert body["items"][0]["reminders"] == {
        "generation": 1,
        "occurrences": 2,
        "first_at": body["items"][0]["reminders"]["first_at"],
        "last_at": body["items"][0]["reminders"]["last_at"],
    }

    # Outside the window a reminder is genuinely new: generation moves.
    from services import interactions as interactions_service

    now = datetime.now(UTC)
    await interactions_service.record_reminder(
        ws, project, "inter-remind", "ask", actor="admin", now=now
    )
    later = await interactions_service.record_reminder(
        ws, project, "inter-remind", "ask", actor="admin", now=now + timedelta(minutes=20)
    )
    assert later["generation"] == 2
    assert later["deduplicated"] is False


async def test_reminder_refuses_settled_and_foreign_interactions(
    canonical_store, seed, admin_client
) -> None:
    ws, project = await seed("inter-remind-settled")

    # Canonical state is re-read at reminder time: a foreign or unknown id is
    # the same 404 as a settled one, so the door is no existence oracle.
    missing = admin_client.post(
        f"/v1/workspaces/{ws}/interactions/inter-missing/ask/remind",
        params={"project_id": project},
    )
    assert missing.status_code == 404

    cancelled = admin_client.post("/v1/hitl/inter-remind-settled/ask/cancel")
    assert cancelled.status_code == 200
    after = admin_client.post(
        f"/v1/workspaces/{ws}/interactions/inter-remind-settled/ask/remind",
        params={"project_id": project},
    )
    assert after.status_code == 404


async def test_remind_refuses_a_run_living_in_another_workspace(
    canonical_store, seed, admin_client
) -> None:
    """The path Workspace scopes the write, not just membership.

    A Run living in Workspace B is not remindable through Workspace A's
    door — even for a member of A (or an admin of both): the reminder must
    refuse with the same 404 as a missing target and write no evidence row,
    so the door cannot become a cross-Workspace existence oracle.
    """
    from services.interactions import reminder_store, reminders_of
    from services.workspace_authority import set_member

    ws_a, project_a = await seed("inter-xws-a")
    ws_b, _project_b = await seed("inter-xws-b")
    foreign_path = f"/v1/workspaces/{ws_a}/interactions/inter-xws-b/ask/remind"

    # Admin of both Workspaces: the path still names the wrong Workspace.
    assert admin_client.post(foreign_path).status_code == 404
    assert admin_client.post(foreign_path, params={"project_id": project_a}).status_code == 404

    # A member of Workspace A only — the exact fail-open shape: membership
    # and Project authorization pass, but the Run is not A's to remind.
    outsider = _client_for("xws-outsider")
    try:
        await set_member(ws_a, user_id="xws-outsider", role="editor")
        assert outsider.post(foreign_path).status_code == 404
        assert outsider.post(foreign_path, params={"project_id": project_a}).status_code == 404
    finally:
        _drop_user("xws-outsider")

    # No evidence row was minted under either Workspace's key.
    assert reminders_of(ws_a, "inter-xws-b", "ask") is None
    assert reminders_of(ws_b, "inter-xws-b", "ask") is None
    assert [key for key, _row in reminder_store.items() if "inter-xws-b" in str(key)] == []

    # Positive control: the owning Workspace's door still reminds (the fix
    # is a scope check, not a blanket refusal).
    own = admin_client.post(f"/v1/workspaces/{ws_b}/interactions/inter-xws-b/ask/remind")
    assert own.status_code == 200, own.text
    assert own.json()["generation"] == 1


async def test_audit_kept_malformed_answer_stays_pending_without_duplicate_projection(
    canonical_store, seed, admin_client
) -> None:
    """A kept-for-audit submission is not a resolution.

    The store persists a malformed verdict submission on the still-live
    pause (200, Run stays PAUSED). The projection must show that
    interaction exactly once — pending — not also as answered with
    inflated counts; only a consuming answer moves it to answered.
    """
    ws, project = await seed("inter-malformed", node_type="human.approve_draft")
    interaction_id = "inter-malformed/ask"

    blank = admin_client.post("/v1/hitl/inter-malformed/ask/answer", json={"verdict": "   "})
    assert blank.status_code == 200, blank.text
    assert blank.json()["run_status"] == "paused"

    # The submission is durable audit evidence on the live pause...
    record = await canonical_store.get("inter-malformed")
    assert record is not None and record.run.status is RunStatus.PAUSED
    assert record.hitl_answers["ask"]["verdict"] == "   "

    # ...but the interaction is listed once, as pending, with honest counts.
    body = admin_client.get(
        f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
    ).json()
    matching = [item for item in body["items"] if item["interaction_id"] == interaction_id]
    assert len(matching) == 1
    assert matching[0]["status"] == "pending"
    assert body["counts_by_status"] == {"pending": 1}
    assert body["pending_count"] == 1

    # A consuming verdict settles it: exactly one answered item, no pending.
    settled = admin_client.post("/v1/hitl/inter-malformed/ask/answer", json={"verdict": "approve"})
    assert settled.status_code == 200, settled.text
    resolved = admin_client.get(
        f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
    ).json()
    matching = [item for item in resolved["items"] if item["interaction_id"] == interaction_id]
    assert len(matching) == 1
    assert matching[0]["status"] == "answered"
    assert matching[0]["answer"]["verdict"] == "approve"
    assert resolved["counts_by_status"] == {"answered": 1}
    assert resolved["pending_count"] == 0


async def test_reassignment_revokes_the_stale_reviewer_binding(
    canonical_store, seed, admin_client
) -> None:
    ws, project = await seed("inter-reassign", reviewer_id="first-reviewer")
    from services.workspace_authority import canonical_store_for_tests, set_member

    from maistro.projects.scope import ProjectMembership

    await set_member(ws, user_id="first-reviewer", role="editor")
    await set_member(ws, user_id="second-reviewer", role="editor")
    projects = canonical_store_for_tests().project_store
    for reviewer in ("first-reviewer", "second-reviewer"):
        await projects.set_membership(
            ProjectMembership(
                workspace_id=ws,
                project_id=project,
                principal_id=reviewer,
                grants={"hitl.inspect", "hitl.answer"},
            )
        )

    first = _client_for("first-reviewer")
    second = _client_for("second-reviewer")
    try:
        # Before reassignment the pause's binding admits only its reviewer:
        # the answer door refuses the other grant-holding reviewer outright.
        assert (
            second.post("/v1/hitl/inter-reassign/ask/answer", json={"answer": "early"}).status_code
            == 404
        )
        record = await canonical_store.get("inter-reassign")
        assert record is not None and record.run.status is RunStatus.PAUSED

        # The projection discloses the binding it is about to move.
        body = admin_client.get(
            f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
        ).json()
        assert body["items"][0]["recipient"] == {"reviewer_id": "first-reviewer"}

        reassigned = admin_client.post(
            "/v1/hitl/inter-reassign/ask/reassign", json={"reviewer_id": "second-reviewer"}
        )
        assert reassigned.status_code == 200, reassigned.text
        assert reassigned.json()["reviewer_id"] == "second-reviewer"
        assert reassigned.json()["run_status"] == "paused"

        # The stale link is revoked in the same durable write: the previous
        # reviewer's access is gone the moment the reassignment returns, and
        # the new reviewer's is live.
        assert (
            first.post("/v1/hitl/inter-reassign/ask/answer", json={"answer": "stale"}).status_code
            == 404
        )
        assert second.get("/v1/hitl/inter-reassign/ask").status_code == 200

        # Only the new reviewer can settle the interaction.
        stale_answer = first.post("/v1/hitl/inter-reassign/ask/answer", json={"answer": "no"})
        assert stale_answer.status_code == 404
        answered = second.post("/v1/hitl/inter-reassign/ask/answer", json={"answer": "yes"})
        assert answered.status_code == 200

        # The projection records who reassigned, from canonical evidence only.
        resolved = admin_client.get(
            f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
        ).json()
        item = next(
            item for item in resolved["items"] if item["interaction_id"] == "inter-reassign/ask"
        )
        assert item["status"] == "answered"
        assert item["recipient"]["reviewer_id"] == "second-reviewer"
        assert item["recipient"]["reviewer_reassigned_from"] == "first-reviewer"
        assert item["recipient"]["reviewer_assigned_by"] == "admin"
    finally:
        _drop_user("first-reviewer")
        _drop_user("second-reviewer")


async def test_reassignment_requires_management_authority_and_a_live_pause(
    canonical_store, seed, admin_client
) -> None:
    ws, project = await seed("inter-reassign-authz", reviewer_id="some-reviewer")
    from services.workspace_authority import canonical_store_for_tests, set_member

    from maistro.projects.scope import ProjectMembership

    await set_member(ws, user_id="answer-only-reviewer", role="editor")
    projects = canonical_store_for_tests().project_store
    await projects.set_membership(
        ProjectMembership(
            workspace_id=ws,
            project_id=project,
            principal_id="answer-only-reviewer",
            # answer authority, no cancel/management grant
            grants={"hitl.inspect", "hitl.answer"},
        )
    )

    reviewer = _client_for("answer-only-reviewer")
    try:
        refused = reviewer.post(
            "/v1/hitl/inter-reassign-authz/ask/reassign", json={"reviewer_id": "whoever"}
        )
        assert refused.status_code == 404
        record = await canonical_store.get("inter-reassign-authz")
        assert record is not None
        assert record.run.status is RunStatus.PAUSED

        blank = admin_client.post(
            "/v1/hitl/inter-reassign-authz/ask/reassign", json={"reviewer_id": "  "}
        )
        assert blank.status_code == 422

        # Management authority rebinds; the pause's binding still gates its
        # own cancellation, so the same admin first moves the binding to
        # themselves — reassignment is the escape hatch for exactly this
        # deadlock — and only then cancels the live pause.
        self_rebind = admin_client.post(
            "/v1/hitl/inter-reassign-authz/ask/reassign", json={"reviewer_id": "admin"}
        )
        assert self_rebind.status_code == 200, self_rebind.text
        cancelled = admin_client.post("/v1/hitl/inter-reassign-authz/ask/cancel")
        assert cancelled.status_code == 200
        settled = admin_client.post(
            "/v1/hitl/inter-reassign-authz/ask/reassign", json={"reviewer_id": "whoever"}
        )
        assert settled.status_code == 409
    finally:
        _drop_user("answer-only-reviewer")


async def test_an_external_response_updates_attention_and_the_projection_without_a_duplicate_store(
    canonical_store, seed, admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC: the response lands on the existing Waiting, not in a new place.

    Attention and the interaction projection both derive from the durable
    pause; the answer settles through the canonical HITL door; and removing
    the durable record removes the answered interaction from the projection,
    which is only possible when nothing else stores it.
    """
    ws, project = await seed("inter-answer")
    interaction_id = "inter-answer/ask"

    from services.attention import list_attention

    before = await list_attention("admin", ws, now=datetime.now(UTC))
    assert before is not None
    assert interaction_id in {item["source_id"] for item in before["items"]}

    answered = admin_client.post(
        "/v1/hitl/inter-answer/ask/answer", json={"answer": "approved by external reviewer"}
    )
    assert answered.status_code == 200

    # The same source id leaves Attention because the canonical pause is gone.
    after = await list_attention("admin", ws, now=datetime.now(UTC))
    assert after is not None
    assert interaction_id not in {item["source_id"] for item in after["items"]}

    # The projection shows the answered interaction with the response the
    # door accepted — read from the Run's own durable answer evidence.
    body = admin_client.get(
        f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
    ).json()
    item = next(item for item in body["items"] if item["interaction_id"] == interaction_id)
    assert item["status"] == "answered"
    assert item["answer"]["answer"] == "approved by external reviewer"
    assert item["answer_href"] is None

    # No duplicate store: delete the durable record and the answered
    # interaction vanishes from the projection. A second lifecycle store
    # would keep serving it.
    canonical_store._rows.pop("inter-answer", None)
    emptied = admin_client.get(
        f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
    ).json()
    assert [item["interaction_id"] for item in emptied["items"]] == []

    # The only thing this slice persists is reminder evidence — a preference
    # ledger like Attention's dismissals, carrying no lifecycle state.
    from services.interactions import REMINDERS_STORE, reminder_store

    assert reminder_store._store_name == REMINDERS_STORE == "interaction_reminders"
    reminder_keys = [key for key, _record in reminder_store.items() if "inter-answer" in str(key)]
    assert reminder_keys == []  # nothing wrote lifecycle rows for this interaction


async def test_anonymous_and_non_member_cannot_read_or_remind(canonical_store, seed) -> None:
    ws, project = await seed("inter-anon")
    from fastapi.testclient import TestClient as _TC
    from main import app

    anon = _TC(app)
    assert anon.get(f"/v1/workspaces/{ws}/interactions").status_code == 401
    assert (
        anon.post(
            f"/v1/workspaces/{ws}/interactions/inter-anon/ask/remind",
            params={"project_id": project},
        ).status_code
        == 401
    )


async def test_a_workspace_wide_list_discloses_only_authorized_projects(
    canonical_store, seed, admin_client
) -> None:
    """Omitting the project selector grants nothing (#1110).

    The selector-less walk covers exactly the Project set `authorize_project`
    admits for the caller — the same resolution the HITL door applies before
    scanning. A Project whose membership explicitly denies `hitl.inspect` is
    withheld from the page even though Workspace membership alone permits
    inspection elsewhere, so this door cannot be the weaker reader that
    routes around a denial the canonical resolver honors.
    """
    from services.project_authority import create_project
    from services.workspace_authority import canonical_store_for_tests, set_member

    from maistro.projects.scope import ProjectMembership

    ws, root_project = await seed("inter-filter-root")
    child = await create_project(
        ws, parent_project_id=root_project, name="Filter child", principal_id="admin"
    )
    child_run = "inter-filter-child"
    await canonical_store.create(
        _paused_record(child_run, workspace_id=ws, project_id=child.project_id)
    )
    try:
        await set_member(ws, user_id="filter-reader", role="editor")
        projects = canonical_store_for_tests().project_store
        # Granted on the root, explicitly denied on the child: the resolver's
        # own answer, not a second opinion written here.
        await projects.set_membership(
            ProjectMembership(
                workspace_id=ws,
                project_id=root_project,
                principal_id="filter-reader",
                grants={"hitl.inspect"},
            )
        )
        await projects.set_membership(
            ProjectMembership(
                workspace_id=ws,
                project_id=child.project_id,
                principal_id="filter-reader",
                denies={"hitl.inspect"},
            )
        )
        reader = _client_for("filter-reader")

        # The selector-less walk discloses the authorized Project's pending
        # interaction; the explicitly denied Project's is withheld.
        body = reader.get(f"/v1/workspaces/{ws}/interactions").json()
        assert {item["interaction_id"] for item in body["items"]} == {"inter-filter-root/ask"}
        assert body["project_id"] is None

        # Naming the granted Project explicitly answers identically.
        named = reader.get(
            f"/v1/workspaces/{ws}/interactions", params={"project_id": root_project}
        ).json()
        assert [item["interaction_id"] for item in named["items"]] == ["inter-filter-root/ask"]

        # Naming the denied Project is refused outright, as everywhere else.
        denied = reader.get(
            f"/v1/workspaces/{ws}/interactions", params={"project_id": child.project_id}
        )
        assert denied.status_code == 404
    finally:
        _drop_user("filter-reader")
        canonical_store._rows.pop(child_run, None)


async def test_remind_without_a_selector_authorizes_the_canonical_project(
    canonical_store, seed, admin_client
) -> None:
    """Project authority follows the pause, not the request (#1110).

    The pause's canonical Project is authorized before any evidence is
    written, so a member the Project explicitly denies `hitl.inspect` cannot
    remind by omitting the selector — the refusal is a 404 that writes no
    evidence row, the same fail-closed answer the HITL door gives, so the
    reminder door is no weaker than the inspection boundary it summarizes.
    """
    from services.interactions import reminders_of
    from services.workspace_authority import canonical_store_for_tests, set_member

    from maistro.projects.scope import ProjectMembership

    ws, project = await seed("inter-remind-authz")
    remind_path = f"/v1/workspaces/{ws}/interactions/inter-remind-authz/ask/remind"

    await set_member(ws, user_id="remind-granted", role="editor")
    await set_member(ws, user_id="remind-denied", role="editor")
    projects = canonical_store_for_tests().project_store
    await projects.set_membership(
        ProjectMembership(
            workspace_id=ws,
            project_id=project,
            principal_id="remind-denied",
            denies={"hitl.inspect"},
        )
    )
    granted = _client_for("remind-granted")
    denied = _client_for("remind-denied")
    try:
        # Denied on the pause's own Project: no evidence row, and a 404 that
        # does not disclose the interaction's existence.
        refused = denied.post(remind_path)
        assert refused.status_code == 404
        assert reminders_of(ws, "inter-remind-authz", "ask") is None

        # Every other Workspace member (Workspace membership permits
        # inspection) can remind without naming the Project.
        ok = granted.post(remind_path)
        assert ok.status_code == 200, ok.text
        assert ok.json()["generation"] == 1
        evidence = reminders_of(ws, "inter-remind-authz", "ask")
        assert evidence is not None and evidence["generation"] == 1
    finally:
        _drop_user("remind-granted")
        _drop_user("remind-denied")


async def test_a_reminder_selector_must_name_the_canonical_project(
    canonical_store, seed, admin_client
) -> None:
    """A selector is never a grant for someone else's interaction (#1110).

    Authority on a sibling Project does not license reminding a Run that
    lives in another Project of the same Workspace: the selector must name
    the pause's canonical Project, so reminder evidence can never be written
    for — or attributed to — a Project the interaction does not belong to.
    """
    from services.interactions import reminders_of
    from services.project_authority import create_project
    from services.workspace_authority import canonical_store_for_tests, set_member

    from maistro.projects.scope import ProjectMembership

    ws, root_project = await seed("inter-remind-selector")
    child = await create_project(
        ws, parent_project_id=root_project, name="Selector child", principal_id="admin"
    )
    await set_member(ws, user_id="selector-holder", role="editor")
    projects = canonical_store_for_tests().project_store
    # Pure positive authority on the sibling Project: no denies anywhere, so
    # the refusal below can only be the mismatch check, not a resolver deny.
    await projects.set_membership(
        ProjectMembership(
            workspace_id=ws,
            project_id=child.project_id,
            principal_id="selector-holder",
            grants={"hitl.inspect"},
        )
    )
    holder = _client_for("selector-holder")
    try:
        # Authorized selector, wrong interaction: refused without disclosure,
        # even though the named Project itself is one the caller may read.
        wrong = holder.post(
            f"/v1/workspaces/{ws}/interactions/inter-remind-selector/ask/remind",
            params={"project_id": child.project_id},
        )
        assert wrong.status_code == 404
        assert reminders_of(ws, "inter-remind-selector", "ask") is None

        # Control: naming the pause's canonical Project itself reminds, and
        # the evidence is attributed to the Project the interaction lives in.
        canonical = holder.post(
            f"/v1/workspaces/{ws}/interactions/inter-remind-selector/ask/remind",
            params={"project_id": root_project},
        )
        assert canonical.status_code == 200, canonical.text
        evidence = reminders_of(ws, "inter-remind-selector", "ask")
        assert evidence is not None and evidence["generation"] == 1
    finally:
        _drop_user("selector-holder")


async def test_the_read_and_remind_doors_require_the_route_permission(
    canonical_store, seed, authed_client
) -> None:
    """Coarse route gate first: `dags.write` before any data is touched.

    A signed-in principal without the elevated permission gets the same 403
    on both doors, whatever Workspaces or Projects exist — the disclosure
    question never even comes up (routes/interactions.py refusals).
    """
    ws, project = await seed("inter-perm")
    read = authed_client.get(f"/v1/workspaces/{ws}/interactions")
    assert read.status_code == 403
    assert "dags.write" in read.json()["detail"]
    remind = authed_client.post(
        f"/v1/workspaces/{ws}/interactions/inter-perm/ask/remind",
        params={"project_id": project},
    )
    assert remind.status_code == 403
    assert "dags.write" in remind.json()["detail"]


async def test_membership_revoked_between_the_precheck_and_the_walk_returns_404(
    canonical_store, seed, admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The projection re-checks membership; a mid-request revocation is 404.

    The route's precheck passes, then the projection's own `is_member` (the
    second import site) refuses: `list_interactions` returns None — the
    fail-closed answer a revoked member shares with a non-member — and the
    route maps it to the same 404 as a missing Workspace.
    """
    import services.interactions as interactions_module

    ws, _project = await seed("inter-revoked")

    async def _revoked(user_id: str, workspace_id: str) -> bool:
        return False

    monkeypatch.setattr(interactions_module, "is_member", _revoked)
    body = admin_client.get(f"/v1/workspaces/{ws}/interactions")
    assert body.status_code == 404
    assert body.json()["detail"] == "workspace not found"

    # The service boundary answers the same way for a caller who never was
    # a member — None, indistinguishable from a missing Workspace.
    assert await interactions_module.list_interactions("stranger", ws) is None


async def test_a_remind_selector_the_caller_is_not_authorized_for_is_a_404(
    canonical_store, seed, admin_client
) -> None:
    """An explicit selector is authorized, not trusted (#1110).

    A Workspace member with `dags.write` who names a Project they hold no
    `hitl.inspect` on gets the same 404 as a missing Workspace, and no
    evidence row — naming the selector must not turn into a grant.
    """
    from services.interactions import reminders_of
    from services.workspace_authority import canonical_store_for_tests, set_member

    from maistro.projects.scope import ProjectMembership

    ws, project = await seed("inter-remind-unauth")
    remind_path = f"/v1/workspaces/{ws}/interactions/inter-remind-unauth/ask/remind"

    await set_member(ws, user_id="selector-unauth", role="editor")
    projects = canonical_store_for_tests().project_store
    await projects.set_membership(
        ProjectMembership(
            workspace_id=ws,
            project_id=project,
            principal_id="selector-unauth",
            denies={"hitl.inspect"},
        )
    )
    caller = _client_for("selector-unauth")
    try:
        refused = caller.post(remind_path, params={"project_id": project})
        assert refused.status_code == 404
        assert reminders_of(ws, "inter-remind-unauth", "ask") is None

        # Control: the same door admits an authorized caller naming the
        # same selector, so the refusal above is authorization, not shape.
        ok = admin_client.post(remind_path, params={"project_id": project})
        assert ok.status_code == 200, ok.text
        assert reminders_of(ws, "inter-remind-unauth", "ask") is not None
    finally:
        _drop_user("selector-unauth")


async def test_without_the_graph_spine_reminders_are_503_and_the_page_is_honestly_empty(
    canonical_store, seed, admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Standalone deployments have no spine; each door degrades its own way.

    The reminder write cannot record evidence without the canonical store,
    so it answers 503 rather than pretending. The read side is a projection:
    it discloses an empty page with a 200, exactly like Attention's
    unavailable-source posture — never a 500.
    """
    from services import dag_agents
    from services.dag_agents import CanonicalGraphUnavailable

    ws, project = await seed("inter-no-spine")

    def _refuse() -> None:
        raise CanonicalGraphUnavailable("canonical graph execution spine is unavailable")

    monkeypatch.setattr(dag_agents, "get_run_store", _refuse)

    remind = admin_client.post(
        f"/v1/workspaces/{ws}/interactions/inter-no-spine/ask/remind",
        params={"project_id": project},
    )
    assert remind.status_code == 503
    assert "canonical execution spine" in remind.json()["detail"]

    page = admin_client.get(f"/v1/workspaces/{ws}/interactions", params={"project_id": project})
    assert page.status_code == 200
    assert page.json()["items"] == []
    assert page.json()["pending_count"] == 0


async def test_reassignment_refuses_an_elapsed_deadline_without_moving_the_binding(
    canonical_store, seed, admin_client
) -> None:
    """A deadline that has elapsed is the store's refusal, mapped to 409.

    The node still projects as pending (expiry is the tick's job, not the
    walk's), so the route reaches the canonical write — and the store's
    answerable rule refuses: reassignment neither extends a deadline nor
    revokes a binding whose interaction is already due.
    """
    from services.interactions import reminders_of

    ws, _project = await seed(
        "inter-reassign-expired",
        reviewer_id="still-bound-reviewer",
        deadline=datetime.now(UTC) - timedelta(minutes=5),
    )
    record = await canonical_store.get("inter-reassign-expired")
    assert record is not None
    before = record.graph_state.metadata["pauses"]["ask"]["metadata"]["reviewer_id"]

    refused = admin_client.post(
        "/v1/hitl/inter-reassign-expired/ask/reassign", json={"reviewer_id": "next-reviewer"}
    )
    assert refused.status_code == 409

    after = await canonical_store.get("inter-reassign-expired")
    assert after is not None
    binding = after.graph_state.metadata["pauses"]["ask"]["metadata"]
    assert binding["reviewer_id"] == before == "still-bound-reviewer"
    assert "reviewer_binding_epoch" not in binding
    assert reminders_of(ws, "inter-reassign-expired", "ask") is None


async def test_reassign_maps_a_lost_settlement_race_to_404(
    canonical_store, seed, admin_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that settles between the pre-read and the write is 404, not 500.

    The reassign route reads the record, then hands the write to the store;
    a concurrent answer/cancel can consume the pause in that window (the
    canonical settlement-crash window #2721 repairs). The loser of the race
    gets the route's one missing-run answer, and the pause stays settled.
    """

    async def _lost_race(*args: Any, **kwargs: Any) -> Any:
        raise KeyError("run settled concurrently")

    monkeypatch.setattr(canonical_store, "reassign_hitl", _lost_race)
    _ws, _project = await seed("inter-reassign-race", reviewer_id="first-reviewer")

    refused = admin_client.post(
        "/v1/hitl/inter-reassign-race/ask/reassign", json={"reviewer_id": "second-reviewer"}
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "run not found"

    record = await canonical_store.get("inter-reassign-race")
    assert record is not None
    assert record.run.status is RunStatus.PAUSED


async def test_a_settled_interaction_projects_its_retained_pause_evidence(
    canonical_store, seed, admin_client
) -> None:
    """Cancelled interactions disclose the delivery evidence the pause kept.

    Settlement retains the pause on the record (`hitl_settlements`), so the
    resolved history projects it with the reviewer binding and delivery
    block that were true when it settled — without re-opening any door:
    every action href is None for a settled interaction.
    """
    ws, project = await seed(
        "inter-settled-evidence",
        reviewer_id="gone-reviewer",
        extra_pause_metadata={"delivery": {"channel": "email", "status": "sent"}},
    )
    # The pause's binding gates its own cancellation; management moves the
    # binding first (the documented deadlock escape), then settles it.
    self_rebind = admin_client.post(
        "/v1/hitl/inter-settled-evidence/ask/reassign", json={"reviewer_id": "admin"}
    )
    assert self_rebind.status_code == 200, self_rebind.text
    cancelled = admin_client.post("/v1/hitl/inter-settled-evidence/ask/cancel")
    assert cancelled.status_code == 200, cancelled.text

    body = admin_client.get(
        f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
    ).json()
    item = next(
        entry for entry in body["items"] if entry["interaction_id"] == "inter-settled-evidence/ask"
    )
    assert item["status"] == "cancelled"
    assert item["settled_at"] is not None
    assert item["deadline"] is None
    # The retained pause keeps the binding that was true when it settled:
    # management moved it to the settling actor first, and the evidence
    # records both the new binding and who it replaced.
    assert item["recipient"]["reviewer_id"] == "admin"
    assert item["recipient"]["reviewer_reassigned_from"] == "gone-reviewer"
    assert item["delivery"] == {"channel": "email", "status": "sent"}
    assert item["delivery_status"] == "sent"
    assert item["answer_href"] is None
    assert item["remind_href"] is None
    assert item["reassign_href"] is None
    assert item["cancel_href"] is None
    assert body["counts_by_status"]["cancelled"] == 1


async def test_a_delivery_block_without_a_stated_verdict_is_recorded(
    canonical_store, seed, admin_client
) -> None:
    """A delivery block the channel wrote without an outcome reads `recorded`.

    The projection never invents an outcome: a block that carries channel
    facts but no status/state/outcome is disclosed verbatim and its status
    says the delivery was recorded, not that it succeeded.
    """
    ws, project = await seed(
        "inter-delivery-unstated",
        extra_pause_metadata={"delivery": {"channel": "email", "provider_message_id": "pm-9"}},
    )

    body = admin_client.get(
        f"/v1/workspaces/{ws}/interactions", params={"project_id": project}
    ).json()
    item = body["items"][0]
    assert item["delivery"] == {"channel": "email", "provider_message_id": "pm-9"}
    assert item["delivery_status"] == "recorded"


async def test_the_pending_walk_caps_at_the_projection_ceiling(
    canonical_store, seed, admin_client
) -> None:
    """One Workspace cannot grow the page past the projection ceiling.

    The walk stops once a Project's scan has filled `_MAX_INTERACTIONS`
    items: the page stays bounded, the counts stay honest about what was
    walked, and the next Project's scan is withheld until the next page —
    a flooded Workspace cannot starve the responder.
    """
    from services.interactions import _MAX_INTERACTIONS
    from services.project_authority import create_project
    from services.workspace_authority import canonical_store_for_tests

    ws, root_project = await seed("inter-cap-base")
    root = await canonical_store_for_tests().project_store.root_for_workspace(ws)
    for index in range(_MAX_INTERACTIONS + 5):
        await canonical_store.create(
            _paused_record(f"inter-cap-root-{index}", workspace_id=ws, project_id=root.project_id)
        )
    # A second authorized Project in the same Workspace, also past the
    # ceiling (the seeded base record brings the root to 206): whichever
    # Project the walk reaches first fills the ceiling, so the assertion
    # below is order-independent.
    child = await create_project(
        ws, parent_project_id=root_project, name="Cap child", principal_id="admin"
    )
    for index in range(_MAX_INTERACTIONS + 6):
        await canonical_store.create(
            _paused_record(f"inter-cap-child-{index}", workspace_id=ws, project_id=child.project_id)
        )

    body = admin_client.get(
        f"/v1/workspaces/{ws}/interactions",
        params={"limit": _MAX_INTERACTIONS + 50},
    ).json()
    # The page itself is bounded at the ceiling...
    assert len(body["items"]) == _MAX_INTERACTIONS
    # ...while the counts disclose exactly one Project's scan — the walk
    # halted (412 pending interactions exist; 206 were walked).
    assert body["pending_count"] == _MAX_INTERACTIONS + 6
    assert body["counts_by_status"]["pending"] == _MAX_INTERACTIONS + 6


async def test_a_corrupt_deadline_does_not_break_the_projection(
    canonical_store, seed, admin_client
) -> None:
    """A pause whose persisted deadline is not an ISO timestamp still lists.

    `hitl_deadline` refuses to parse a corrupt `resume_at`; the projection
    degrades that one field to None and keeps disclosing the interaction —
    a corrupt deadline must not hide a person's pending work.
    """
    from services.workspace_authority import canonical_store_for_tests, create_workspace

    workspace = await create_workspace(
        creator_user_id="admin",
        name="Interactions-corrupt-deadline",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    root = await canonical_store_for_tests().project_store.root_for_workspace(workspace.id)
    record = _paused_record(
        "inter-corrupt-deadline", workspace_id=workspace.id, project_id=root.project_id
    )
    state = record.graph_state.model_copy(
        update={
            "metadata": {
                **record.graph_state.metadata,
                "pauses": {
                    "ask": {
                        "kind": "hitl",
                        "metadata": dict(record.graph_state.metadata["pauses"]["ask"]["metadata"]),
                        "resume_at": "not-a-timestamp",
                    }
                },
            }
        }
    )
    await canonical_store.create(record.model_copy(update={"graph_state": state}))

    body = admin_client.get(
        f"/v1/workspaces/{workspace.id}/interactions",
        params={"project_id": root.project_id},
    ).json()
    assert [item["interaction_id"] for item in body["items"]] == ["inter-corrupt-deadline/ask"]
    assert body["items"][0]["deadline"] is None


async def test_a_reminder_for_an_unpaused_node_of_a_paused_run_is_404(
    canonical_store, seed, admin_client
) -> None:
    """Reminding a node that holds no human pause names nothing.

    The run is genuinely paused and the caller fully authorized, but node
    `elsewhere` carries no pause — the reminder door answers the one 404 it
    answers for settled and foreign targets, and writes no evidence.
    """
    from services.interactions import reminders_of

    ws, project = await seed("inter-wrong-node")
    remind = admin_client.post(
        f"/v1/workspaces/{ws}/interactions/inter-wrong-node/elsewhere/remind",
        params={"project_id": project},
    )
    assert remind.status_code == 404
    assert reminders_of(ws, "inter-wrong-node", "elsewhere") is None


def test_degraded_pause_and_reminder_evidence_disclose_nothing_and_never_raise() -> None:
    """Corrupt durable shapes produce honest emptiness, not exceptions.

    `_pause_metadata_of` returns no metadata when the pauses projection or
    the pause entry itself is not a mapping; `_parse_or_none` returns None
    for blank and unparseable reminder stamps — so the projection and the
    dedupe window degrade field-by-field instead of hiding the page.
    """
    import services.interactions as interactions_module

    from maistro.graph.execution_state import GraphExecutionState

    base = _paused_record("inter-junk", workspace_id="ws", project_id="p")
    no_pauses = base.model_copy(
        update={
            "graph_state": GraphExecutionState(
                run_id="inter-junk",
                active_node_ids=("ask",),
                blackboard_snapshot={},
                metadata={"initial_inputs": {}, "hitl_answers": {}},
            )
        }
    )
    junk_pause = base.model_copy(
        update={
            "graph_state": GraphExecutionState(
                run_id="inter-junk",
                active_node_ids=("ask",),
                blackboard_snapshot={},
                metadata={
                    "initial_inputs": {},
                    "hitl_answers": {},
                    "pauses": {"ask": "not-a-mapping"},
                },
            )
        }
    )
    assert interactions_module._pause_metadata_of(no_pauses, "ask") == {}
    assert interactions_module._pause_metadata_of(junk_pause, "ask") == {}
    assert interactions_module._parse_or_none("") is None
    assert interactions_module._parse_or_none("   ") is None
    assert interactions_module._parse_or_none("not-a-timestamp") is None
    parsed = interactions_module._parse_or_none("2026-12-08T12:00:00+00:00")
    assert parsed is not None and parsed.tzinfo is not None
    naive = interactions_module._parse_or_none("2026-12-08T12:00:00")
    assert naive is not None and naive.tzinfo is not None


async def test_resolved_history_degrades_honestly_and_never_crosses_workspaces(
    canonical_store, seed
) -> None:
    """The resolved window is bounded by what the store can honestly give.

    A store without the recent-Runs projection contributes nothing; a store
    whose projection fails contributes nothing; a record from another
    Workspace never enters this Workspace's history — and a reminder for a
    run the store cannot even read names nothing.
    """
    import services.interactions as interactions_module

    from maistro.graph.execution_state import GraphExecutionState

    class ProjectionlessStore:
        pass

    class FailingStore:
        def list_for_project(self, project_id: str, *, limit: int) -> list[Any]:
            raise RuntimeError("projection unavailable")

    class UnreadableStore:
        async def get(self, run_id: str) -> Any:
            raise RuntimeError("store read failed")

    def _settled_record(run_id: str, workspace_id: str) -> Any:
        base = _paused_record(run_id, workspace_id=workspace_id, project_id="p")
        return base.model_copy(
            update={
                "graph_state": GraphExecutionState(
                    run_id=run_id,
                    active_node_ids=(),
                    blackboard_snapshot={},
                    metadata={
                        "initial_inputs": {},
                        "hitl_answers": {},
                        "hitl_settlements": {
                            "ask": {
                                "outcome": "cancelled",
                                "decided_at": "2026-12-08T12:00:00+00:00",
                            }
                        },
                    },
                )
            }
        )

    ws, _project = await seed("inter-degrade")
    assert await interactions_module._resolved_records(ProjectionlessStore(), "p") == []
    assert await interactions_module._resolved_records(FailingStore(), "p") == []

    own = _settled_record("inter-degrade-own", ws)
    foreign = _settled_record("inter-degrade-foreign", "other-workspace")
    items = interactions_module._resolved_interactions([foreign, own], ws)
    assert [item["interaction_id"] for item in items] == ["inter-degrade-own/ask"]

    found = await interactions_module._pending_interaction_or_none(
        UnreadableStore(),
        "inter-degrade-own",
        "ask",
        workspace_id=ws,
    )
    assert found is None
