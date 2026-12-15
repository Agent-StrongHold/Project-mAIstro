"""Make on the versioned artifact model over HTTP (make-versions slice).

Drives `routes.design_versions` through FastAPI against the real
`PgArtifactVersionStore` over a SQLite file (the same harness shape as
`packages/maistro-design/tests/test_artifact_versions.py`), so version rows,
review states and locks are the real ones. Workspace membership and the
canonical Run reader are faked at their seams: what is pinned here is what the
routes do with their answers.
"""

from __future__ import annotations

import asyncio
import pathlib
import sqlite3
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from routes import design_versions as routes  # noqa: E402
from services import design_versions as dv  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from maistro.identity import Principal  # noqa: E402
from maistro.runs.model import RunStatus  # noqa: E402
from maistro.runs.scoped_reads import RunNotVisible  # noqa: E402

pytestmark = [pytest.mark.contract("boundary")]

sqlite3.register_adapter(datetime, lambda value: value.astimezone(UTC).isoformat())

_DDL = (
    """
    CREATE TABLE design_artifact_versions (
        id TEXT PRIMARY KEY, org_id TEXT NOT NULL, project_id TEXT NOT NULL,
        lineage_id TEXT NOT NULL, version INTEGER NOT NULL, kind TEXT NOT NULL,
        origin TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', format TEXT,
        content TEXT NOT NULL DEFAULT '', url TEXT, trust_tier TEXT NOT NULL DEFAULT 't3',
        state TEXT NOT NULL DEFAULT 'draft', parent_version INTEGER, fork_lineage_id TEXT,
        fork_version INTEGER, brief_ref TEXT, decision_inputs_json TEXT,
        author TEXT NOT NULL DEFAULT '', run_id TEXT, node_run_id TEXT, attempt_id TEXT,
        content_sha TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE (project_id, lineage_id, version)
    )
    """,
    """
    CREATE TABLE design_artifact_locks (
        lock_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, project_id TEXT NOT NULL,
        lineage_id TEXT NOT NULL, scope TEXT NOT NULL, version INTEGER, address TEXT,
        decision_ref TEXT, decision_digest TEXT, reason TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
        released_at TEXT, released_by TEXT
    )
    """,
)

WS = "ws-1"
OTHER_WS = "ws-2"
PROJECT = "11111111-1111-1111-1111-111111111111"
ROLES = {
    ("owner", WS): "owner",
    ("viewer", WS): "viewer",
    ("owner", OTHER_WS): "owner",
}


class _DesignStore:
    """The design project store seam: a session factory plus scoped `get`."""

    def __init__(self, db: pathlib.Path) -> None:
        engine = create_engine(f"sqlite:///{db}")
        connection = engine.connect()
        for statement in _DDL:
            connection.execute(text(statement))
        connection.commit()

        class Session:
            async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
                return connection.execute(statement, params or {})

            async def commit(self) -> None:
                connection.commit()

        @asynccontextmanager
        async def factory() -> Any:
            yield Session()

        self.session_factory = factory

    async def get(self, project_id: str, *, org_id: str) -> Any:
        return object() if project_id == PROJECT and org_id == "default-org" else None


class _RunReader:
    def __init__(self) -> None:
        self.runs: dict[str, Any] = {}

    def add(self, run_id: str, answer: str, *, actor: str = "owner", **extra: Any) -> None:
        self.runs[run_id] = SimpleNamespace(
            run_id=run_id,
            actor_principal_id=actor,
            status=extra.get("status", RunStatus.COMPLETED),
            result={"answer": answer, "answer_truncated": extra.get("truncated", False)},
        )

    async def get_run(self, run_id: str, *, principal_id: str) -> Any:
        if run_id not in self.runs:
            raise RunNotVisible
        return self.runs[run_id]

    async def list_node_runs(self, run_id: str, *, principal_id: str) -> list[Any]:
        return [SimpleNamespace(node_run_id=f"{run_id}-nr")]

    async def list_attempts(self, run_id: str, node_run_id: str, *, principal_id: str) -> list[Any]:
        return [SimpleNamespace(attempt_id=f"{run_id}-a")]


@pytest.fixture()
def harness(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    dv.reset_for_tests()
    store = _DesignStore(tmp_path / "v.sqlite3")
    reader = _RunReader()

    async def _role(user_id: str, workspace_id: str) -> str | None:
        return ROLES.get((user_id, workspace_id))

    monkeypatch.setattr(routes, "member_role", _role)
    monkeypatch.setattr(routes, "_require_ready", lambda: None)
    monkeypatch.setattr(routes, "_require_store", lambda: store)
    import services.engine as engine_module

    monkeypatch.setattr(engine_module, "get_engine", lambda: SimpleNamespace(run_reader=reader))

    app = FastAPI()

    @app.middleware("http")
    async def _principal(request: Request, call_next: Any) -> Any:
        user = request.headers.get("x-test-user")
        if user:
            request.state.principal = Principal(user_id=user)
        return await call_next(request)

    app.include_router(routes.router, prefix="/v1")
    client = TestClient(app)
    yield SimpleNamespace(client=client, store=store, reader=reader)
    dv.reset_for_tests()


def _base(ws: str = WS) -> str:
    return f"/v1/design/workspaces/{ws}/artifacts"


def _deck(*slides: tuple[str, str], title: str = "Deck") -> dict[str, Any]:
    return {
        "kind": "deck",
        "title": title,
        "slides": [{"address": f"slides.{sid}", "html": html, "notes": ""} for sid, html in slides],
    }


def _as(user: str) -> dict[str, str]:
    return {"x-test-user": user}


def _create(h: Any, content: dict[str, Any] | None = None, editor: str = "deck") -> dict[str, Any]:
    body = {
        "design_project_id": PROJECT,
        "editor": editor,
        "content": content or _deck(("a", "<h1>One</h1>"), ("b", "<h1>Two</h1>")),
    }
    r = h.client.post(_base(), json=body, headers=_as("owner"))
    assert r.status_code == 201, r.text
    return r.json()


class TestCreateAndRead:
    def test_create_records_a_human_v1_bound_to_the_workspace(self, harness: Any) -> None:
        created = _create(harness)
        version = created["version"]
        assert version["version"] == 1 and version["origin"] == "human"
        assert version["kind"] == "manual_edit" and version["author"] == "owner"
        assert version["run_id"] is None and version["format"] == "json"
        assert [s["address"] for s in version["document"]["slides"]] == ["slides.a", "slides.b"]
        lineage = created["lineage"]["lineage_id"]

        listed = harness.client.get(_base(), headers=_as("viewer")).json()
        assert [row["lineage_id"] for row in listed] == [lineage]
        versions = harness.client.get(f"{_base()}/{lineage}/versions", headers=_as("viewer"))
        assert versions.status_code == 200
        assert [v["version"] for v in versions.json()["versions"]] == [1]

    def test_non_member_gets_404_and_viewer_cannot_write(self, harness: Any) -> None:
        lineage = _create(harness)["lineage"]["lineage_id"]
        assert harness.client.get(_base(), headers=_as("stranger")).status_code == 404
        r = harness.client.get(f"{_base()}/{lineage}/versions", headers=_as("stranger"))
        assert r.status_code == 404
        r = harness.client.post(
            f"{_base()}/{lineage}/edits",
            json={"parent_version": 1, "content": _deck(("a", "<p>x</p>"))},
            headers=_as("viewer"),
        )
        assert r.status_code == 403
        assert harness.client.get(_base(), headers={}).status_code == 401

    def test_a_lineage_is_invisible_from_another_workspace(self, harness: Any) -> None:
        lineage = _create(harness)["lineage"]["lineage_id"]
        r = harness.client.get(f"{_base(OTHER_WS)}/{lineage}/versions", headers=_as("owner"))
        assert r.status_code == 404
        assert harness.client.get(_base(OTHER_WS), headers=_as("owner")).json() == []

    def test_scan_failure_refuses_the_write_and_binds_nothing(self, harness: Any) -> None:
        body = {
            "design_project_id": PROJECT,
            "editor": "deck",
            "content": _deck(("a", "<script>alert(1)</script>")),
        }
        r = harness.client.post(_base(), json=body, headers=_as("owner"))
        assert r.status_code == 422
        assert r.json()["detail"]["flags"]
        assert dv.lineages_in_workspace(WS) == []

    def test_invalid_documents_and_unknown_projects_are_refused(self, harness: Any) -> None:
        bad = {"kind": "deck", "title": "", "slides": [{"address": "nope", "html": ""}]}
        r = harness.client.post(
            _base(),
            json={"design_project_id": PROJECT, "editor": "deck", "content": bad},
            headers=_as("owner"),
        )
        assert r.status_code == 422
        r = harness.client.post(
            _base(),
            json={"design_project_id": "missing", "editor": "deck", "content": _deck(("a", ""))},
            headers=_as("owner"),
        )
        assert r.status_code == 404

    def test_fixed_page_lineage_round_trips_layers(self, harness: Any) -> None:
        content = {
            "kind": "fixed_page",
            "title": "Poster",
            "layers": [
                {
                    "address": "layers.layer-1",
                    "name": "Title",
                    "text": "Hello",
                    "x": 10,
                    "y": 20,
                    "width": 300,
                    "height": 90,
                    "color": "#172033",
                    "background": "#ffffff",
                }
            ],
        }
        created = _create(harness, content, editor="fixed_page")
        assert created["version"]["document"]["layers"][0]["address"] == "layers.layer-1"
        lineage = created["lineage"]["lineage_id"]
        harness.reader.add("run-x", '<slide index="1"><p>x</p></slide>')
        r = harness.client.post(
            f"{_base()}/{lineage}/refinements",
            json={"parent_version": 1, "run_id": "run-x"},
            headers=_as("owner"),
        )
        assert r.status_code == 422


class TestManualEdits:
    def test_edit_appends_with_parent_and_diff(self, harness: Any) -> None:
        lineage = _create(harness)["lineage"]["lineage_id"]
        r = harness.client.post(
            f"{_base()}/{lineage}/edits",
            json={
                "parent_version": 1,
                "content": _deck(("a", "<h1>One!</h1>"), ("b", "<h1>Two</h1>"), ("c", "<p>3</p>")),
            },
            headers=_as("owner"),
        )
        assert r.status_code == 201, r.text
        assert (r.json()["version"], r.json()["parent_version"]) == (2, 1)
        got = harness.client.get(f"{_base()}/{lineage}/versions/2", headers=_as("owner")).json()
        assert {row["address"]: row["change"] for row in got["diff"]} == {
            "slides.a": "modified",
            "slides.b": "unchanged",
            "slides.c": "added",
        }

    def test_a_stale_parent_is_a_409(self, harness: Any) -> None:
        lineage = _create(harness)["lineage"]["lineage_id"]
        body = {"parent_version": 1, "content": _deck(("a", "<p>x</p>"))}
        assert (
            harness.client.post(
                f"{_base()}/{lineage}/edits", json=body, headers=_as("owner")
            ).status_code
            == 201
        )
        r = harness.client.post(f"{_base()}/{lineage}/edits", json=body, headers=_as("owner"))
        assert r.status_code == 409

    def test_region_lock_binds_only_the_addresses_an_edit_changes(self, harness: Any) -> None:
        created = _create(harness)
        lineage = created["lineage"]["lineage_id"]
        service = dv.artifact_service(harness.store)
        asyncio.run(
            service.lock_region(
                org_id="default-org",
                project_id=PROJECT,
                lineage_id=lineage,
                version=1,
                address="slides.a",
                created_by="owner",
            )
        )
        touch_b = _deck(("a", "<h1>One</h1>"), ("b", "<h1>Changed</h1>"))
        r = harness.client.post(
            f"{_base()}/{lineage}/edits",
            json={"parent_version": 1, "content": touch_b},
            headers=_as("owner"),
        )
        assert r.status_code == 201, r.text
        touch_a = _deck(("a", "<h1>Locked?</h1>"), ("b", "<h1>Changed</h1>"))
        r = harness.client.post(
            f"{_base()}/{lineage}/edits",
            json={"parent_version": 2, "content": touch_a},
            headers=_as("owner"),
        )
        assert r.status_code == 409
        assert r.json()["detail"]["conflicts"][0]["scope"] == "region"


class TestAgentRefinements:
    def _lineage(self, harness: Any) -> str:
        return _create(harness)["lineage"]["lineage_id"]

    def test_refinement_lands_as_an_agent_draft_with_run_provenance(self, harness: Any) -> None:
        lineage = self._lineage(harness)
        harness.reader.add("run-1", 'Sure. <slide index="2"><h1>Two, better</h1></slide>')
        r = harness.client.post(
            f"{_base()}/{lineage}/refinements",
            json={"parent_version": 1, "run_id": "run-1"},
            headers=_as("owner"),
        )
        assert r.status_code == 201, r.text
        draft = r.json()
        assert draft["origin"] == "agent" and draft["state"] == "draft"
        assert draft["kind"] == "refinement" and draft["author"] == ""
        assert (draft["run_id"], draft["node_run_id"], draft["attempt_id"]) == (
            "run-1",
            "run-1-nr",
            "run-1-a",
        )
        assert draft["changed_addresses"] == ["slides.b"]
        row = next(row for row in draft["diff"] if row["address"] == "slides.b")
        assert row["before"]["html"] == "<h1>Two</h1>"
        assert row["after"]["html"] == "<h1>Two, better</h1>"

        # While the suggestion awaits review, neither a manual save nor a
        # second refinement may stack on top of it.
        r = harness.client.post(
            f"{_base()}/{lineage}/edits",
            json={"parent_version": 2, "content": _deck(("a", "<p>x</p>"))},
            headers=_as("owner"),
        )
        assert r.status_code == 409

    def test_selection_targets_the_selected_slide(self, harness: Any) -> None:
        lineage = self._lineage(harness)
        harness.reader.add("run-2", "<slide><h1>Selected rewrite</h1></slide>")
        r = harness.client.post(
            f"{_base()}/{lineage}/refinements",
            json={
                "parent_version": 1,
                "run_id": "run-2",
                "selection": {"kind": "slide", "address": "slides.a"},
            },
            headers=_as("owner"),
        )
        assert r.status_code == 201, r.text
        slides = r.json()["document"]["slides"]
        assert [s["html"] for s in slides] == ["<h1>Selected rewrite</h1>", "<h1>Two</h1>"]

    def test_unindexed_slide_without_selection_is_a_new_slide(self, harness: Any) -> None:
        lineage = self._lineage(harness)
        harness.reader.add("run-3", "<slide><h1>New</h1></slide>")
        r = harness.client.post(
            f"{_base()}/{lineage}/refinements",
            json={"parent_version": 1, "run_id": "run-3"},
            headers=_as("owner"),
        )
        assert r.status_code == 201
        assert [row["change"] for row in r.json()["diff"]] == ["unchanged", "unchanged", "added"]

    @pytest.mark.parametrize(
        ("setup", "body_extra", "status"),
        [
            ({"answer": "<slide>x</slide>", "actor": "someone-else"}, {}, 403),
            ({"answer": "<slide>x</slide>", "status": RunStatus.RUNNING}, {}, 409),
            ({"answer": "<slide>x</slide>"}, {"reply": "<slide>forged</slide>"}, 422),
            ({"answer": "no markup here"}, {}, 422),
            ({"answer": "<slide><script>x</script></slide>"}, {}, 422),
        ],
    )
    def test_agent_origin_is_never_a_client_claim(
        self, harness: Any, setup: dict[str, Any], body_extra: dict[str, Any], status: int
    ) -> None:
        lineage = self._lineage(harness)
        answer = setup.pop("answer")
        harness.reader.add("run-z", answer, **setup)
        r = harness.client.post(
            f"{_base()}/{lineage}/refinements",
            json={"parent_version": 1, "run_id": "run-z", **body_extra},
            headers=_as("owner"),
        )
        assert r.status_code == status, r.text
        versions = harness.client.get(f"{_base()}/{lineage}/versions", headers=_as("owner"))
        assert [v["version"] for v in versions.json()["versions"]] == [1]

    def test_an_unknown_run_is_a_404(self, harness: Any) -> None:
        lineage = self._lineage(harness)
        r = harness.client.post(
            f"{_base()}/{lineage}/refinements",
            json={"parent_version": 1, "run_id": "nope"},
            headers=_as("owner"),
        )
        assert r.status_code == 404

    def test_a_truncated_answer_accepts_a_matching_longer_reply(self, harness: Any) -> None:
        lineage = self._lineage(harness)
        full = '<slide index="1"><h1>' + "x" * 50 + "</h1></slide>"
        harness.reader.add("run-t", full[:20], truncated=True)
        r = harness.client.post(
            f"{_base()}/{lineage}/refinements",
            json={"parent_version": 1, "run_id": "run-t", "reply": full},
            headers=_as("owner"),
        )
        assert r.status_code == 201, r.text


class TestReview:
    def _draft(self, harness: Any) -> str:
        lineage = _create(harness)["lineage"]["lineage_id"]
        harness.reader.add(
            "run-r",
            '<slide index="1"><h1>One*</h1></slide><slide index="2"><h1>Two*</h1></slide>',
        )
        r = harness.client.post(
            f"{_base()}/{lineage}/refinements",
            json={"parent_version": 1, "run_id": "run-r"},
            headers=_as("owner"),
        )
        assert r.status_code == 201, r.text
        return lineage

    def test_mixed_decisions_merge_server_side_and_reject_the_draft(self, harness: Any) -> None:
        lineage = self._draft(harness)
        r = harness.client.post(
            f"{_base()}/{lineage}/versions/2/resolve",
            json={"accepted_addresses": ["slides.b"]},
            headers=_as("owner"),
        )
        assert r.status_code == 200, r.text
        result = r.json()
        assert result["draft"]["state"] == "rejected"
        merged = result["merged"]
        assert (merged["version"], merged["origin"], merged["author"]) == (3, "human", "owner")
        assert [s["html"] for s in merged["document"]["slides"]] == [
            "<h1>One</h1>",
            "<h1>Two*</h1>",
        ]

    def test_accepting_every_change_accepts_the_draft(self, harness: Any) -> None:
        lineage = self._draft(harness)
        r = harness.client.post(
            f"{_base()}/{lineage}/versions/2/resolve",
            json={"accepted_addresses": ["slides.a", "slides.b"]},
            headers=_as("owner"),
        )
        assert r.status_code == 200
        assert r.json()["draft"]["state"] == "accepted" and r.json()["merged"] is None

    def test_rejecting_everything_rejects_the_draft(self, harness: Any) -> None:
        lineage = self._draft(harness)
        r = harness.client.post(
            f"{_base()}/{lineage}/versions/2/resolve",
            json={"accepted_addresses": []},
            headers=_as("owner"),
        )
        assert r.json()["draft"]["state"] == "rejected" and r.json()["merged"] is None
        # Rejected is terminal, and a manual edit may now continue from it.
        assert (
            harness.client.post(
                f"{_base()}/{lineage}/versions/2/accept", headers=_as("owner")
            ).status_code
            == 409
        )
        r = harness.client.post(
            f"{_base()}/{lineage}/edits",
            json={"parent_version": 2, "content": _deck(("a", "<p>next</p>"))},
            headers=_as("owner"),
        )
        assert r.status_code == 201

    def test_accept_and_reject_routes_transition_once(self, harness: Any) -> None:
        lineage = self._draft(harness)
        r = harness.client.post(f"{_base()}/{lineage}/versions/2/reject", headers=_as("owner"))
        assert r.status_code == 200 and r.json()["state"] == "rejected"
        r = harness.client.post(f"{_base()}/{lineage}/versions/2/reject", headers=_as("owner"))
        assert r.status_code == 409
        assert (
            harness.client.post(
                f"{_base()}/{lineage}/versions/9/accept", headers=_as("owner")
            ).status_code
            == 404
        )

    def test_only_the_pending_agent_draft_can_be_resolved(self, harness: Any) -> None:
        lineage = _create(harness)["lineage"]["lineage_id"]
        r = harness.client.post(
            f"{_base()}/{lineage}/versions/1/resolve",
            json={"accepted_addresses": []},
            headers=_as("owner"),
        )
        assert r.status_code == 409


class TestDocumentHelpers:
    def test_merge_keeps_parent_rows_for_rejected_and_drops_rejected_additions(self) -> None:
        parent = dv.DeckDocument.model_validate(_deck(("a", "1"), ("b", "2")))
        draft = dv.DeckDocument.model_validate(_deck(("a", "1*"), ("b", "2*"), ("c", "3")))
        merged = dv.merge_decisions(parent, draft, {"slides.b"})
        assert [(s.address, s.html) for s in merged.slides] == [
            ("slides.a", "1"),
            ("slides.b", "2*"),
        ]

    def test_diff_reports_removals(self) -> None:
        before = dv.DeckDocument.model_validate(_deck(("a", "1"), ("b", "2")))
        after = dv.DeckDocument.model_validate(_deck(("b", "2")))
        rows = dv.diff_documents(before, after)
        assert [(row["address"], row["change"]) for row in rows] == [
            ("slides.b", "unchanged"),
            ("slides.a", "removed"),
        ]

    def test_duplicate_addresses_are_refused(self) -> None:
        with pytest.raises(dv.DocumentRejected):
            dv.parse_document("deck", _deck(("a", "1"), ("a", "2")))
