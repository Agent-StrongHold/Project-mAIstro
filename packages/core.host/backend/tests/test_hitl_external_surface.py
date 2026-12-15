"""The external interaction surface, mounted on the real HITL door (#2720).

AC-by-AC evidence for "render schema-driven external interaction surfaces",
driven over HTTP against the production route rather than against the library
directly (the library's own cases live in
`packages/maistro-core/tests/test_external_interaction_surface.py`):

* the rendered page is a real accessible document derived from a versioned
  schema, and it posts to the one governed answer seam the product's own UI
  already uses — so no parallel settlement path exists (`test_surface_posts_to_t…
  and the `…_refuses_a_client_named_pause` case);
* no client-side authority: the durable approval receipt the store stamps is
  never disclosed into the page, and a submission that names execution state is
  refused by the canonical door;
* scope cannot widen: a graph-authored pause payload cannot add a field, a
  target, or an upload slot to the surface it is rendered from;
* the isolated surface is read-only and deadline-aware, and it is not offered
  for a wait that no person owes.

The compatibility store is bound explicitly (these fixtures seed the
document-shaped store directly), the same isolation `test_hitl_door.py` uses.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from services.workspace_authority import create_workspace

from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

CSP = "Content-Security-Policy"


def page_of(response) -> str:
    return response.text


@pytest.fixture(autouse=True)
def _bind_compatibility_store_to_explicit_hitl_test_seam(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services import dag_agents

    from maistro.graph.durable_runs import InMemoryDurableRunStore

    store = InMemoryDurableRunStore()
    monkeypatch.setattr(dag_agents, "get_canonical_run_store", lambda: store)


def _paused_node_run(run_id: str, node_id: str) -> NodeRun:
    node_run = NodeRun(run_id=run_id, node_id=node_id, ordinal=1)
    node_run = transition_node_run(node_run, RunStatus.QUEUED)
    node_run = transition_node_run(node_run, RunStatus.RUNNING)
    return transition_node_run(node_run, RunStatus.PAUSED)


def _pause_record(
    run_id: str,
    *,
    workspace_id: str,
    project_id: str,
    node_id: str = "ask",
    kind: str = "hitl",
    metadata: dict[str, Any] | None = None,
    resume_at: str | None = None,
) -> DurableRunRecord:
    """One Run parked on a human pause, the way the durable executor leaves it."""
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="external surface",
        nodes=[Node(node_id=node_id, node_type="human.ask_question")],
    )
    run = Run(
        run_id=run_id,
        workspace_id=graph.workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    run = transition_run(run, RunStatus.QUEUED)
    run = transition_run(run, RunStatus.RUNNING)
    run = transition_run(run, RunStatus.PAUSED)
    pause: dict[str, Any] = {"kind": kind, "metadata": dict(metadata or {})}
    if resume_at is not None:
        pause["resume_at"] = resume_at
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=(node_id,),
        blackboard_snapshot={},
        metadata={"initial_inputs": {}, "hitl_answers": {}, "pauses": {node_id: pause}},
    )
    return DurableRunRecord(
        run=run,
        graph_state=state,
        node_runs=(_paused_node_run(run_id, node_id),),
        version=1,
    )


@pytest.fixture
def seeded(admin_client):
    """Seed a pause into the app's own store and clean the row afterwards."""
    from services.dag_agents import get_run_store

    store = get_run_store()
    created: list[str] = []

    async def _seed(run_id: str, **kwargs: Any) -> str:
        workspace = await create_workspace(
            creator_user_id="admin",
            name=f"Surface Workspace-{run_id}",
            persona_template_id="default",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
        from services.workspace_authority import canonical_store_for_tests

        root = await canonical_store_for_tests().project_store.root_for_workspace(workspace.id)
        await store.create(
            _pause_record(run_id, workspace_id=workspace.id, project_id=root.project_id, **kwargs)
        )
        created.append(run_id)
        return root.project_id

    yield admin_client, _seed
    for run_id in created:
        store._rows.pop(run_id, None)


async def test_the_door_renders_a_versioned_accessible_surface(seeded) -> None:
    """AC1: a real page, from a versioned schema, for a clarification pause."""
    client, seed = seeded
    project_id = await seed(
        "surface-clarify",
        metadata={
            "paused_reason": "awaiting_human_answer",
            "question": "Which region should host it?",
            "response_kind": "choice",
            "choices": ["eu", "us"],
        },
    )

    response = client.get("/v1/hitl/surface-clarify/ask/surface")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    # The host's own product-wide CSP is not replaced by a surface response: the
    # app middleware's floor still applies. The surface's stricter floor rides in
    # the document itself, and CSP policies stack rather than override, so the
    # page is executed under both. A proxy that drops the header cannot loosen
    # what the document already forbids.
    assert "form-action" in response.headers[CSP]
    assert "script-src &#x27;none&#x27;; style-src &#x27;none&#x27;" in page_of(response)
    assert '<meta http-equiv="Content-Security-Policy"' in page_of(response)
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    page = response.text
    assert "<!doctype html>" in page
    assert '<h1 id="surface-title">Which region should host it?</h1>' in page
    assert "schema v1" in page
    assert 'name="answer" value="eu"' in page and 'name="answer" value="us"' in page
    assert "<label for=" in page
    # The page posts to the canonical seam for exactly this pause.
    assert 'action="/v1/hitl/surface-clarify/ask/answer"' in page
    assert project_id  # the fixture bound the record to a real Project root


async def test_surface_posts_to_the_one_governed_answer_door(seeded) -> None:
    """No parallel settlement path: the rendered action is the existing seam."""
    client, seed = seeded
    await seed("surface-seam", metadata={"paused_reason": "awaiting_human_answer"})

    page = client.get("/v1/hitl/surface-seam/ask/surface").text

    assert 'method="post"' in page
    assert page.count('action="/v1/hitl/surface-seam/ask/answer"') == 1
    assert "/answer?" not in page  # no query-string identity smuggling
    assert client.post("/v1/hitl/surface-seam/ask/answer", json={"answer": "eu"}).status_code == 200


async def test_no_form_encoded_settlement_door_exists(seeded) -> None:
    """The rendered page is a projection, never a second tokenless settlement path.

    The page posts to the one governed answer seam, and that seam accepts the
    product's own JSON contract only. A browser-shaped form-encoded body must be
    refused rather than half-believed: #2720 ships the surface representation,
    while the host that carries a visitor's submission to the seam is #2719's
    scoped gateway, whose own acceptance criteria name the CSRF defenses a
    cookie-authenticated form door would need. This case pins that the door has
    not grown a tokenless form path in the meantime, and that a refused
    submission leaves the canonical pause exactly as it was — still answerable
    through the seam, and settled by nothing else.
    """
    client, seed = seeded
    await seed("surface-form-boundary", metadata={"paused_reason": "awaiting_human_answer"})

    page = client.get("/v1/hitl/surface-form-boundary/ask/surface").text
    assert 'enctype="application/x-www-form-urlencoded"' in page

    form = client.post(
        "/v1/hitl/surface-form-boundary/ask/answer", data={"answer": "refused-by-encoding"}
    )
    assert form.status_code == 422

    multipart = client.post(
        "/v1/hitl/surface-form-boundary/ask/answer",
        files={"answer": ("note.txt", b"still refused", "text/plain")},
    )
    assert multipart.status_code == 422

    # Neither refusal settled anything: the pause is still pending, and the
    # governed seam still answers it once.
    assert client.get("/v1/hitl/surface-form-boundary/ask").status_code == 200
    assert (
        client.post("/v1/hitl/surface-form-boundary/ask/answer", json={"answer": "eu"}).status_code
        == 200
    )


async def test_an_approval_surface_never_discloses_its_receipt(seeded) -> None:
    """The pause receipt is a server-side fact, so it is not in the page.

    Answering a capability approval requires `expected_approval_request_id`
    matching the receipt the store stamped. The surface renders the decision,
    and the host supplies the receipt at the seam — a visitor holding the page
    cannot read it, and cannot forge it either.
    """
    client, seed = seeded
    await seed(
        "surface-approval",
        node_id="approve",
        metadata={
            "paused_reason": "awaiting_human_approval",
            "question": "Restart the affected host?",
            "approval_request_id": "apr-secret-receipt",
        },
    )

    page = client.get("/v1/hitl/surface-approval/approve/surface").text

    assert "apr-secret-receipt" not in page
    assert 'value="approve"' in page and 'value="reject"' in page
    assert '<fieldset id="fieldset-decision">' in page


async def test_an_approval_answer_without_the_receipt_is_refused(seeded) -> None:
    """The seam still re-authorizes: the surface grants nothing by itself."""
    client, seed = seeded
    await seed(
        "surface-approval-answer",
        node_id="approve",
        metadata={
            "paused_reason": "awaiting_human_approval",
            "question": "Restart?",
            "approval_request_id": "apr-1",
        },
    )

    response = client.post(
        "/v1/hitl/surface-approval-answer/approve/answer", json={"decision": "approve"}
    )

    assert response.status_code in (409, 422)


async def test_a_client_named_pause_is_refused_at_the_door(seeded) -> None:
    """AC2 end to end: posting execution state is refused, not believed."""
    client, seed = seeded
    await seed("surface-reserved", metadata={"paused_reason": "awaiting_human_answer"})

    response = client.post(
        "/v1/hitl/surface-reserved/ask/answer", json={"answer": "eu", "_pause": "mine"}
    )

    assert response.status_code == 422
    assert "reserved" in response.json()["detail"]


async def test_untrusted_context_renders_as_escaped_text(seeded) -> None:
    """AC1 (untrusted content): node-authored markup cannot become a script."""
    client, seed = seeded
    await seed(
        "surface-escape",
        metadata={
            "paused_reason": "awaiting_human_answer",
            "question": "Approve <b>this</b>?",
            "context_markdown": "<script>alert(document.cookie)</script>",
        },
    )

    page = client.get("/v1/hitl/surface-escape/ask/surface").text

    assert "<script>" not in page
    assert "&lt;script&gt;alert(document.cookie)&lt;/script&gt;" in page
    assert "<b>this</b>" not in page


async def test_a_graph_payload_cannot_add_fields_or_targets(seeded) -> None:
    """AC3: the pause payload cannot widen the surface it is rendered from."""
    client, seed = seeded
    await seed(
        "surface-hostile-payload",
        metadata={
            "paused_reason": "awaiting_human_answer",
            "question": "Pick one",
            "response_kind": {"route": "/v1/tasks"},
            "choices": ["a" * 400, {"url": "https://evil.example"}],
            "run_id": "someone-elses-run",
            "status": "completed",
        },
    )

    response = client.get("/v1/hitl/surface-hostile-payload/ask/surface")

    assert response.status_code == 200
    page = response.text
    assert 'name="answer"' in page
    assert "/v1/tasks" not in page
    assert "evil.example" not in page
    assert 'name="run_id"' not in page and 'name="status"' not in page


async def test_a_review_pause_renders_an_editor_not_a_one_liner(seeded) -> None:
    client, seed = seeded
    await seed(
        "surface-review",
        node_id="review",
        metadata={
            "paused_reason": "awaiting_human_review",
            "question": "Edit the press release",
            "draft": "First paragraph.",
        },
    )

    page = client.get("/v1/hitl/surface-review/review/surface").text

    assert "<textarea" in page
    assert 'name="revision"' in page
    assert ">First paragraph.</textarea>" in page


async def test_a_machine_wait_offers_no_surface(seeded) -> None:
    """A pause nobody owes an answer to has no page — same refusal as the door."""
    client, seed = seeded
    await seed(
        "surface-machine",
        kind="timer",
        metadata={"paused_reason": "awaiting_harness"},
    )

    assert client.get("/v1/hitl/surface-machine/ask/surface").status_code == 404


async def test_an_unprojectable_pause_reason_refuses_rather_than_guessing(seeded) -> None:
    """A human pause reason this surface does not know gets a refusal, not a page.

    The mirror of the canonical pause vocabulary is deliberate: when a new human
    node kind lands, its pauses must not be rendered as some other kind of
    interaction that happens to have a form.
    """
    client, seed = seeded
    await seed(
        "surface-unknown-reason",
        metadata={"paused_reason": "awaiting_a_future_human_kind", "question": "?"},
    )

    response = client.get("/v1/hitl/surface-unknown-reason/ask/surface")

    assert response.status_code == 409
    assert "cannot be rendered" in response.json()["detail"]


async def test_an_unparsable_deadline_is_ignored_rather_than_fatal(seeded) -> None:
    """A malformed canonical timestamp withholds the deadline, not the page."""
    client, seed = seeded
    await seed(
        "surface-bad-deadline",
        metadata={"paused_reason": "awaiting_human_answer", "question": "Still fine?"},
        resume_at="not-a-timestamp",
    )

    response = client.get("/v1/hitl/surface-bad-deadline/ask/surface")

    assert response.status_code == 200
    assert "Respond by" not in response.text


async def test_an_unknown_run_offers_no_surface(seeded) -> None:
    client, _seed = seeded
    assert client.get("/v1/hitl/no-such-run/ask/surface").status_code == 404


async def test_an_elapsed_deadline_declines_to_render(seeded) -> None:
    """The page never outlives the pause it describes; expiry stays canonical."""
    client, seed = seeded
    expired = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    await seed(
        "surface-expired",
        metadata={"paused_reason": "awaiting_human_answer", "question": "Late?"},
        resume_at=expired,
    )

    response = client.get("/v1/hitl/surface-expired/ask/surface")

    assert response.status_code == 410
    assert "deadline" in response.json()["detail"]


async def test_an_unscoped_principal_cannot_render_the_surface(authed_client, seeded) -> None:
    """The surface is scoped to the door's own authority; it adds no access."""
    _admin, seed = seeded
    await seed("surface-unscoped", metadata={"paused_reason": "awaiting_human_answer"})

    response = authed_client.get("/v1/hitl/surface-unscoped/ask/surface")

    assert response.status_code == 403
