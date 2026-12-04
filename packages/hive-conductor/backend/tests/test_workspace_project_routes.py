"""Canonical Project tab routes over the canonical scope store (#2553).

These suites pin the HTTP door the Hive Project tabs use:
* tabs read canonical identity (Root anchor + children) — never a second
  store, never the retired PM onboarding records at /v1/projects;
* a foreign Workspace's id, a revoked membership, and an unknown id are the
  same 404 (#1150: no existence oracle);
* structure writes are owner acts: workspaces.write at the middleware, then
  the store's own ADMINISTER re-check, so a stale session that passes the
  middleware after a revocation still meets the store's refusal;
* deleted and rapid-switch contexts answer honestly.

The route layer is thin by design — the store conformance suite
(maistro-core tests/projects/test_scope_store_conformance.py) owns the tree
rules; here we prove the door renders the canonical refusals correctly.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from services import project_authority


def _create_workspace(admin_client: TestClient, name: str = "Project tabs WS") -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _root(admin_client: TestClient, workspace_id: str) -> dict:
    r = admin_client.get(f"/v1/workspaces/{workspace_id}/projects/root")
    assert r.status_code == 200, r.text
    return r.json()


def _create_project(
    admin_client: TestClient, workspace_id: str, parent_project_id: str, name: str
) -> dict:
    r = admin_client.post(
        f"/v1/workspaces/{workspace_id}/projects",
        json={"parent_project_id": parent_project_id, "name": name},
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_tabs_read_canonical_identity(admin_client: TestClient) -> None:
    """The strip's data model: a Root anchor plus real named children."""
    ws = _create_workspace(admin_client, "Tabs canonical")
    root = _root(admin_client, ws)
    assert root["workspace_id"] == ws
    assert root["is_root"] is True

    alpha = _create_project(admin_client, ws, root["project_id"], "Alpha")
    beta = _create_project(admin_client, ws, root["project_id"], "Beta")
    # Generic creation: no mandatory type — the records carry no type field.
    assert "type" not in alpha and "type" not in beta

    kids = admin_client.get(f"/v1/workspaces/{ws}/projects/{root['project_id']}/children")
    assert kids.status_code == 200
    names = [item["name"] for item in kids.json()]
    assert names == ["Alpha", "Beta"]  # canonical order: creation order

    # Nested Projects ride the existing tree rules: a child of a child.
    nested = _create_project(admin_client, ws, alpha["project_id"], "Alpha.delivery")
    assert nested["parent_project_id"] == alpha["project_id"]
    nested_kids = admin_client.get(f"/v1/workspaces/{ws}/projects/{alpha['project_id']}/children")
    assert [item["project_id"] for item in nested_kids.json()] == [nested["project_id"]]


def test_select_and_rename_keep_identity(admin_client: TestClient) -> None:
    """Selecting and renaming never mint a new id: tabs and links survive."""
    ws = _create_workspace(admin_client, "Tabs rename")
    root = _root(admin_client, ws)
    project = _create_project(admin_client, ws, root["project_id"], "Delivery")

    renamed = admin_client.patch(
        f"/v1/workspaces/{ws}/projects/{project['project_id']}",
        json={"name": "Delivery renamed"},
    )
    assert renamed.status_code == 200
    body = renamed.json()
    assert body["project_id"] == project["project_id"]
    assert body["name"] == "Delivery renamed"

    # The deep link resolves the same canonical row after the rename.
    fetched = admin_client.get(f"/v1/workspaces/{ws}/projects/{project['project_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Delivery renamed"

    # Lineage: Root-first ancestry for the host breadcrumb.
    lineage = admin_client.get(f"/v1/workspaces/{ws}/projects/{project['project_id']}/lineage")
    assert lineage.status_code == 200
    ids = [item["project_id"] for item in lineage.json()]
    assert ids[0] == root["project_id"]
    assert ids[-1] == project["project_id"]

    # The Root itself cannot be renamed: its name is the Workspace's own
    # scope label, managed with the Workspace.
    root_refused = admin_client.patch(
        f"/v1/workspaces/{ws}/projects/{root['project_id']}", json={"name": "Not root"}
    )
    assert root_refused.status_code == 409


def test_two_projects_same_workspace_select_independently(admin_client: TestClient) -> None:
    ws = _create_workspace(admin_client, "Tabs two")
    root = _root(admin_client, ws)
    alpha = _create_project(admin_client, ws, root["project_id"], "Alpha")
    beta = _create_project(admin_client, ws, root["project_id"], "Beta")

    first = admin_client.get(f"/v1/workspaces/{ws}/projects/{alpha['project_id']}")
    second = admin_client.get(f"/v1/workspaces/{ws}/projects/{beta['project_id']}")
    assert first.json()["name"] == "Alpha"
    assert second.json()["name"] == "Beta"
    # Rapid alternation — each answer is the Project asked for, never the
    # other one's.
    for expected, pid in (("Alpha", alpha["project_id"]), ("Beta", beta["project_id"])) * 3:
        r = admin_client.get(f"/v1/workspaces/{ws}/projects/{pid}")
        assert r.json()["name"] == expected


def test_foreign_and_unknown_ids_are_the_same_404(admin_client: TestClient) -> None:
    """A deep link is canonical or it is nothing: no existence oracle."""
    ws_one = _create_workspace(admin_client, "Tabs A")
    ws_two = _create_workspace(admin_client, "Tabs B")
    root_one = _root(admin_client, ws_one)
    root_two = _root(admin_client, ws_two)
    project = _create_project(admin_client, ws_one, root_one["project_id"], "Local")

    # The id exists, but the Workspace in the path does not own it.
    foreign = admin_client.get(f"/v1/workspaces/{ws_two}/projects/{project['project_id']}")
    assert foreign.status_code == 404
    unknown = admin_client.get(f"/v1/workspaces/{ws_two}/projects/does-not-exist")
    assert unknown.status_code == 404
    # Indistinguishable answers — including for the children read.
    assert (
        admin_client.get(
            f"/v1/workspaces/{ws_two}/projects/{project['project_id']}/children"
        ).status_code
        == 404
    )
    # The Root fence: another Workspace's Root id under this Workspace's path.
    assert (
        admin_client.get(f"/v1/workspaces/{ws_one}/projects/{root_two['project_id']}").status_code
        == 404
    )


def test_revoked_membership_reads_as_404(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Tabs revoke")
    root = _root(admin_client, ws)
    project = _create_project(admin_client, ws, root["project_id"], "Shared")

    admin_client.post(f"/v1/workspaces/{ws}/members", json={"user_id": "user", "role": "editor"})
    assert (
        authed_client.get(f"/v1/workspaces/{ws}/projects/{project['project_id']}").status_code
        == 200
    )
    admin_client.delete(f"/v1/workspaces/{ws}/members/user")
    # Revocation: the store re-resolves authority on every call (#1150), so
    # the tab a revoked member still has open turns into the same 404 an
    # unknown id gets.
    assert (
        authed_client.get(f"/v1/workspaces/{ws}/projects/{project['project_id']}").status_code
        == 404
    )
    assert authed_client.get(f"/v1/workspaces/{ws}/projects/root").status_code == 404


def test_non_member_writes_are_refused(admin_client: TestClient, authed_client: TestClient) -> None:
    ws = _create_workspace(admin_client, "Tabs writes")
    root = _root(admin_client, ws)
    # The daily user lacks workspaces.write, so the middleware gate refuses
    # before membership — the same shape as tool-bindings and persona swap.
    assert (
        authed_client.post(
            f"/v1/workspaces/{ws}/projects",
            json={"parent_project_id": root["project_id"], "name": "Nope"},
        ).status_code
        == 403
    )


def test_anonymous_requests_are_401() -> None:
    from main import app

    anon = TestClient(app)
    assert anon.get("/v1/workspaces/whatever/projects/root").status_code == 401
    assert anon.get("/v1/workspaces/whatever/projects/whatever/children").status_code == 401


def test_delete_refuses_then_admits(admin_client: TestClient) -> None:
    ws = _create_workspace(admin_client, "Tabs delete")
    root = _root(admin_client, ws)
    parent = _create_project(admin_client, ws, root["project_id"], "Parent")
    child = _create_project(admin_client, ws, parent["project_id"], "Child")

    # Tree rules: a Project with children is not deletable, and the refusal
    # says why instead of surfacing a raw store error.
    refused = admin_client.delete(f"/v1/workspaces/{ws}/projects/{parent['project_id']}")
    assert refused.status_code == 409

    # Root cannot be deleted either.
    assert (
        admin_client.delete(f"/v1/workspaces/{ws}/projects/{root['project_id']}").status_code == 409
    )

    # Delete bottom-up: the empty leaf goes, then its parent.
    assert (
        admin_client.delete(f"/v1/workspaces/{ws}/projects/{child['project_id']}").status_code
        == 204
    )
    assert (
        admin_client.get(f"/v1/workspaces/{ws}/projects/{child['project_id']}").status_code == 404
    )
    assert (
        admin_client.delete(f"/v1/workspaces/{ws}/projects/{parent['project_id']}").status_code
        == 204
    )
    # A deleted Project's deep link refuses — never resurrects.
    assert (
        admin_client.get(f"/v1/workspaces/{ws}/projects/{parent['project_id']}").status_code == 404
    )


def test_deleted_workspace_context_refuses(admin_client: TestClient) -> None:
    ws = _create_workspace(admin_client, "Tabs gone ws")
    root = _root(admin_client, ws)
    project = _create_project(admin_client, ws, root["project_id"], "Doomed")

    assert admin_client.delete(f"/v1/workspaces/{ws}").status_code == 204
    # The whole context is gone: root and project reads refuse, so a tab
    # strip left pointing there cannot resolve anything into fake content.
    assert admin_client.get(f"/v1/workspaces/{ws}/projects/root").status_code == 404
    assert (
        admin_client.get(f"/v1/workspaces/{ws}/projects/{project['project_id']}").status_code == 404
    )


def test_root_rename_via_workspace_stays_one_identity(admin_client: TestClient) -> None:
    """The Workspace's name change never forks the Root Project."""
    ws = _create_workspace(admin_client, "Tabs ws name")
    root_before = _root(admin_client, ws)
    renamed = admin_client.patch(f"/v1/workspaces/{ws}", json={"name": "Tabs ws renamed"})
    assert renamed.status_code == 200
    root_after = _root(admin_client, ws)
    assert root_after["project_id"] == root_before["project_id"]


def test_an_unexpected_store_failure_is_a_controlled_500(
    admin_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store failure outside the refusal vocabulary renders as the generic 500.

    `_serve` maps canonical refusals (404/409) to their own statuses; an
    exception from outside that vocabulary must still be an answer the tab
    surface can show — `project_refusal`'s generic detail — and must not
    leak the underlying error's internals in the response body. The route
    handler attaches the original exception server-side via the `from`
    chain, so the traceback reaches the logs, not the client.
    """

    async def explode(workspace_id: str, principal_id: str) -> object:
        raise RuntimeError("boom: internal store detail")

    monkeypatch.setattr(project_authority, "root_project", explode)
    refused = admin_client.get("/v1/workspaces/whatever/projects/root")
    assert refused.status_code == 500
    assert refused.json()["detail"] == "Project store request failed"
    assert "boom" not in refused.text
