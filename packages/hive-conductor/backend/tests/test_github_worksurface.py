"""End-to-end backend tests for live GitHub `issue -> PR -> checks` worksurface (#2808).

Exercises the real FastAPI app, canonical Workspace authority, canonical
Project scope tree (`chat_run_spine`), composition runtime (`widget-data`),
scoped cache isolation, head-SHA quarantine, webhook deduplication, and
read-only typed adaptive requests.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
import stores
from fastapi.testclient import TestClient
from main import app
from services import github_worksurface, home_layouts, home_projections, project_composition
from services import user_credentials as cred_svc

from maistro.tools.git.github_worksurface import GitHubWorksurfaceReadError

pytestmark = pytest.mark.usefixtures("chat_run_spine")


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch: pytest.MonkeyPatch):
    github_worksurface.reset_for_tests()
    for store in (home_layouts.layout_store, home_projections.dismissal_store):
        for key in list(store.keys()):
            store.pop(key, None)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_SINGLE_USER_MODE", raising=False)
    yield
    github_worksurface.reset_for_tests()


def _set_user_github_token(user_id: str, token: str) -> None:
    store = cred_svc.get_credential_store()
    assert store is not None
    store.set_secret(user_id, "github", token)
    for store in (home_layouts.layout_store, home_projections.dismissal_store):
        for key in list(store.keys()):
            store.pop(key, None)


def _create_workspace(admin_client: TestClient, name: str) -> str:
    r = admin_client.post("/v1/workspaces", json={"persona_template_id": "pm_fleet", "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _add_member(admin_client: TestClient, workspace_id: str, user_id: str, role: str) -> None:
    r = admin_client.post(
        f"/v1/workspaces/{workspace_id}/members", json={"user_id": user_id, "role": role}
    )
    assert r.status_code == 200, r.text


def _create_project(workspace_id: str, name: str) -> str:
    from services.engine import get_engine

    store = get_engine().project_scope_store
    assert store is not None

    async def _make() -> str:
        root = await store.create_root(workspace_id)
        child = await store.create(
            workspace_id=workspace_id, parent_project_id=root.project_id, name=name
        )
        return child.project_id

    return asyncio.run(_make())


def _sample_live_transport(head_sha: str = "3a9bbbb2222222", check_conclusion: str = "failure"):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/acme/review-app":
            return httpx.Response(
                200,
                json={
                    "id": 4201,
                    "full_name": "acme/review-app",
                    "html_url": "https://github.com/acme/review-app",
                    "default_branch": "develop",
                },
            )
        if path == "/repos/acme/review-app/issues":
            return httpx.Response(
                200,
                headers={
                    "Link": '<https://api.github.com/repos/acme/review-app/issues?page=2>; rel="next"'
                },
                json=[
                    {
                        "number": 42,
                        "node_id": "I_42",
                        "title": "Fix check quarantine on force push",
                        "state": "open",
                        "user": {"login": "blake"},
                        "labels": [{"name": "bug"}],
                        "html_url": "https://github.com/acme/review-app/issues/42",
                        "body": "Body with leaked token ghp_" + "Z" * 38,
                    }
                ],
            )
        if path == "/repos/acme/review-app/issues/42/timeline":
            return httpx.Response(
                200,
                json=[
                    {
                        "event": "cross-referenced",
                        "source": {
                            "issue": {
                                "number": 81,
                                "pull_request": {
                                    "url": "https://api.github.com/repos/acme/review-app/pulls/81"
                                },
                            }
                        },
                    }
                ],
            )
        if path == "/repos/acme/review-app/pulls":
            return httpx.Response(
                200,
                json=[
                    {
                        "number": 81,
                        "node_id": "PR_81",
                        "title": "Quarantine old head checks",
                        "state": "open",
                        "body": "Closes #42",
                        "base": {"ref": "develop", "sha": "1111111aaaaaaa"},
                        "head": {
                            "ref": "fix/head-quarantine",
                            "sha": head_sha,
                            "repo": {"full_name": "fork-user/review-app"},
                        },
                        "html_url": "https://github.com/acme/review-app/pull/81",
                        "changed_files": 1,
                        "additions": 14,
                        "deletions": 3,
                    },
                    {
                        "number": 85,
                        "node_id": "PR_85",
                        "title": "Follow-up docs mentioning #42",
                        "state": "closed",
                        "merged_at": "2026-12-14T12:00:00Z",
                        "body": "Context around #42",
                        "base": {"ref": "develop", "sha": "1111111aaaaaaa"},
                        "head": {
                            "ref": "docs/context",
                            "sha": "5555555ddddddd",
                            "repo": {"full_name": "acme/review-app"},
                        },
                        "html_url": "https://github.com/acme/review-app/pull/85",
                        "changed_files": 1,
                        "additions": 2,
                        "deletions": 0,
                    },
                ],
            )
        if path in (
            "/repos/acme/review-app/pulls/81/files",
            "/repos/acme/review-app/pulls/85/files",
        ):
            return httpx.Response(
                200,
                json=[
                    {
                        "filename": "services/checks.py",
                        "status": "modified",
                        "additions": 14,
                        "deletions": 3,
                        "patch": "@@ -1,3 +1,5 @@\n+verify_head_sha()",
                    }
                ],
            )
        if path == f"/repos/acme/review-app/commits/{head_sha}/check-runs":
            return httpx.Response(
                200,
                json={
                    "check_runs": [
                        {
                            "id": 901,
                            "name": "lint",
                            "status": "completed",
                            "conclusion": "success",
                            "head_sha": head_sha,
                            "html_url": "https://github.com/acme/review-app/runs/901",
                            "app": {"name": "GitHub Actions"},
                        },
                        {
                            "id": 902,
                            "name": "unit",
                            "status": "completed",
                            "conclusion": check_conclusion,
                            "head_sha": head_sha,
                            "html_url": "https://github.com/acme/review-app/runs/902",
                            "app": {"name": "GitHub Actions"},
                        },
                        {
                            "id": 903,
                            "name": "e2e",
                            "status": "in_progress",
                            "conclusion": None,
                            "head_sha": head_sha,
                            "html_url": "https://github.com/acme/review-app/runs/903",
                        },
                    ]
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_fail_closed_authorization_and_unbound_unconfigured_states(
    admin_client: TestClient,
    authed_client: TestClient,
) -> None:
    ws = _create_workspace(admin_client, "GitHub Auth WS")
    project_id = _create_project(ws, "Review")
    anon = TestClient(app)

    # Anonymous rejected 401
    assert anon.get(f"/v1/workspaces/{ws}/projects/{project_id}/github/binding").status_code == 401
    assert (
        anon.get(f"/v1/workspaces/{ws}/projects/{project_id}/github/worksurface").status_code == 401
    )

    # Non-member gets 404 (no existence oracle)
    assert (
        authed_client.get(
            f"/v1/workspaces/{ws}/projects/{project_id}/github/worksurface"
        ).status_code
        == 404
    )

    # Viewer can read unbound source honestly, cannot bind (403)
    _add_member(admin_client, ws, "user", "viewer")
    unbound = authed_client.get(f"/v1/workspaces/{ws}/projects/{project_id}/github/worksurface")
    assert unbound.status_code == 200, unbound.text
    body = unbound.json()
    assert body["status"] == "unbound_source"
    assert body["error_kind"] == "unbound_source"
    assert body["checks"] is None

    viewer_bind = authed_client.put(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/binding",
        json={"repo_full_name": "acme/review-app", "verify_remote": False},
    )
    assert viewer_bind.status_code == 403

    # Owner binds repo without GitHub token -> honest unconfigured state (never passing!)
    bound = admin_client.put(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/binding",
        json={"repo_full_name": "acme/review-app", "verify_remote": False},
    )
    assert bound.status_code == 200, bound.text
    assert bound.json()["binding"]["repo_full_name"] == "acme/review-app"

    unconfigured = authed_client.get(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/worksurface"
    )
    assert unconfigured.status_code == 200
    assert unconfigured.json()["status"] == "unconfigured"
    assert unconfigured.json()["error_kind"] == "unconfigured"
    assert unconfigured.json()["checks"] is None


def test_live_shaped_issue_pr_checks_projection_and_widget_data(
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _create_workspace(admin_client, "Live Proof WS")
    project_id = _create_project(ws, "Review")
    # Setting GITHUB_TOKEN alone in multi-user deployment MUST NOT grant credentials to callers.
    with monkeypatch.context() as mp:
        mp.setenv("GITHUB_TOKEN", "ghp_" + "S" * 38)
        assert github_worksurface._resolve_user_github_token("admin") is None
        # Single-user dev fallback works ONLY when GITHUB_SINGLE_USER_MODE=true AND <=1 user exists.
        mp.setenv("GITHUB_SINGLE_USER_MODE", "true")
        assert github_worksurface._resolve_user_github_token("admin") is None  # 2 users seeded!
        mp.setattr(stores, "users", {"admin": stores.users["admin"]})
        assert github_worksurface._resolve_user_github_token("admin") == "ghp_" + "S" * 38

    _set_user_github_token("admin", "ghp_" + "T" * 38)

    transport = _sample_live_transport()
    monkeypatch.setattr(
        "maistro.tools.git.github_worksurface.shared_client",
        lambda timeout=15.0: httpx.AsyncClient(transport=transport),
    )

    bind = admin_client.put(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/binding",
        json={"repo_full_name": "acme/review-app", "verify_remote": True},
    )
    assert bind.status_code == 200, bind.text
    assert bind.json()["binding"]["repo_id"] == 4201
    assert bind.json()["binding"]["verified"] is True

    # Direct worksurface read
    resp = admin_client.get(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/worksurface",
        params={"issue_number": 42, "pr_number": 81},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["provider_truth"] == "github"
    assert data["status"] == "ok"
    assert data["pagination"]["next_cursor"] == "2"
    assert data["selected_issue"]["number"] == 42
    assert "ghp_" not in data["selected_issue"]["body_excerpt"]
    assert len(data["linked_prs"]) == 2
    assert data["linked_prs"][0]["linkage_kind"] == "explicit"
    assert data["linked_prs"][0]["is_fork"] is True
    assert data["linked_prs"][1]["linkage_kind"] == "heuristic"
    assert data["linked_prs"][1]["merged"] is True
    assert data["checks"]["head_sha"] == "3a9bbbb2222222"
    assert data["checks"]["overall_state"] == "failing"
    assert data["checks"]["passed_count"] == 1
    assert data["checks"]["failed_count"] == 1
    assert data["checks"]["pending_count"] == 1
    assert data["correlation_id"]
    assert data["audit_ref"]

    # Add GitHub widgets to Project composition and read through canonical widget-data door
    added = admin_client.post(
        f"/v1/workspaces/{ws}/projects/{project_id}/composition/regions",
        json={
            "module": "github-checks",
            "resourceType": "github_repo",
            "resourceId": "acme/review-app",
            "config": {"pr_number": 81, "only_failing": True},
        },
    )
    assert added.status_code == 200, added.text
    instance_id = added.json()["regions"][0]["id"]

    widget_resp = admin_client.get(
        f"/v1/workspaces/{ws}/projects/{project_id}/composition/widget-data/{instance_id}"
    )
    assert widget_resp.status_code == 200, widget_resp.text
    widget_body = widget_resp.json()
    assert widget_body["status"] == "ok"
    assert widget_body["module"] == "github-checks"
    checks_only_failing = widget_body["data"]["checks"]["checks"]
    assert [c["name"] for c in checks_only_failing] == ["unit"]


def test_ac3_typed_adaptive_request_reuses_region_preserves_prior_and_refuses_writes(
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _create_workspace(admin_client, "Adaptive Proof WS")
    project_id = _create_project(ws, "Review")
    _set_user_github_token("admin", "ghp_" + "A" * 38)
    transport = _sample_live_transport()
    monkeypatch.setattr(
        "maistro.tools.git.github_worksurface.shared_client",
        lambda timeout=15.0: httpx.AsyncClient(transport=transport),
    )
    admin_client.put(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/binding",
        json={"repo_full_name": "acme/review-app", "verify_remote": False},
    )

    # First typed request: linked PRs -> adds github-change-inspector
    r1 = admin_client.post(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/adaptive-request",
        json={"prompt": "Bring up the PRs linked to issue #42", "issue_number": 42},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["module"] == "github-change-inspector"
    assert b1["reused"] is False
    assert len(b1["regions"]) == 1

    # Repeating request reuses the matching adaptive region (no duplicate)
    r1_repeat = admin_client.post(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/adaptive-request",
        json={"prompt": "Bring up the PRs linked to issue #42", "issue_number": 42},
    )
    assert r1_repeat.status_code == 200, r1_repeat.text
    b1_rep = r1_repeat.json()
    assert b1_rep["reused"] is True
    assert b1_rep["instance_id"] == b1["instance_id"]
    assert len(b1_rep["regions"]) == 1

    # Second complementary request: failing checks -> leaves first visible!
    r2 = admin_client.post(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/adaptive-request",
        json={"prompt": "Show the failing checks for PR #81", "pr_number": 81},
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["module"] == "github-checks"
    assert b2["reused"] is False
    modules = {reg["module"] for reg in b2["regions"]}
    assert modules == {"github-change-inspector", "github-checks"}

    # Write/merge intent is refused (HTTP 403) — never piggybacks on read access
    merge_attempt = admin_client.post(
        f"/v1/workspaces/{ws}/projects/{project_id}/github/adaptive-request",
        json={"prompt": "Merge PR #81 now"},
    )
    assert merge_attempt.status_code == 403

    # Audit trail carries entries without leaking token
    audit_entries = list(stores.audit_log.values())
    assert any(e.get("action") == "github_worksurface.read" for e in audit_entries)
    assert all("ghp_" not in str(e) for e in audit_entries)


def test_ac2_and_ac4_project_isolation_stale_cache_webhook_dedup_and_head_quarantine(
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = _create_workspace(admin_client, "Isolation WS")
    proj_a = _create_project(ws, "Project A")
    proj_b = _create_project(ws, "Project B")
    _set_user_github_token("admin", "ghp_" + "B" * 38)

    transport = _sample_live_transport(head_sha="aaaaaaa1111111", check_conclusion="success")
    monkeypatch.setattr(
        "maistro.tools.git.github_worksurface.shared_client",
        lambda timeout=15.0: httpx.AsyncClient(transport=transport),
    )

    admin_client.put(
        f"/v1/workspaces/{ws}/projects/{proj_a}/github/binding",
        json={"repo_full_name": "acme/review-app", "verify_remote": False},
    )

    # Project A reads head aaaaaaa1111111 (populates Project A's scoped cache)
    first_a = admin_client.get(
        f"/v1/workspaces/{ws}/projects/{proj_a}/github/worksurface",
        params={"issue_number": 42, "pr_number": 81},
    )
    assert first_a.status_code == 200
    assert first_a.json()["status"] == "ok"

    # Project B (unbound) must NEVER see Project A's cached data
    read_b = admin_client.get(f"/v1/workspaces/{ws}/projects/{proj_b}/github/worksurface")
    assert read_b.status_code == 200
    assert read_b.json()["status"] == "unbound_source"
    assert read_b.json()["issues"] == []

    # Simulate rate limit on force_refresh -> Project A falls back to its own stale cached data
    rate_limit_transport = httpx.MockTransport(
        lambda _req: httpx.Response(429, headers={"Retry-After": "60"}, json={"message": "limit"})
    )
    monkeypatch.setattr(
        "maistro.tools.git.github_worksurface.shared_client",
        lambda timeout=15.0: httpx.AsyncClient(transport=rate_limit_transport),
    )
    stale_a = admin_client.get(
        f"/v1/workspaces/{ws}/projects/{proj_a}/github/worksurface",
        params={"issue_number": 42, "pr_number": 81, "force_refresh": "true"},
    )
    assert stale_a.status_code == 200
    assert stale_a.json()["stale"] is True
    assert stale_a.json()["error_kind"] == "rate_limited"
    assert stale_a.json()["retry_after_seconds"] == 60

    # Webhook synchronize moves PR #81 to new head bbbbbbb2222222 and deduplicates replay
    wh_body = {
        "delivery_id": "deliv-sync-1",
        "event": "pull_request",
        "payload": {
            "action": "synchronize",
            "repository": {"full_name": "acme/review-app", "id": 4201},
            "pull_request": {"number": 81, "head": {"sha": "bbbbbbb2222222"}},
        },
    }
    wh1 = admin_client.post(
        f"/v1/workspaces/{ws}/projects/{proj_a}/github/webhook-invalidate",
        json=wh_body,
    )
    assert wh1.status_code == 200
    assert wh1.json()["status"] == "invalidated"
    assert wh1.json()["head_sha"] == "bbbbbbb2222222"

    wh_replay = admin_client.post(
        f"/v1/workspaces/{ws}/projects/{proj_a}/github/webhook-invalidate",
        json=wh_body,
    )
    assert wh_replay.status_code == 200
    assert wh_replay.json()["status"] == "duplicate_delivery"

    # Delayed check request pinned to the old head aaaaaaa1111111 is quarantined (never green!)
    monkeypatch.setattr(
        "maistro.tools.git.github_worksurface.shared_client",
        lambda timeout=15.0: httpx.AsyncClient(transport=transport),
    )
    quarantined = admin_client.get(
        f"/v1/workspaces/{ws}/projects/{proj_a}/github/worksurface",
        params={
            "issue_number": 42,
            "pr_number": 81,
            "head_sha": "aaaaaaa1111111",
            "force_refresh": "true",
        },
    )
    assert quarantined.status_code == 200
    assert quarantined.json()["status"] == "stale_head_quarantined"
    assert quarantined.json()["checks"] is None

    # Mid-flight synchronize webhook during fetch_pr_checks MUST quarantine superseded checks
    # and MUST NOT cache the stale result under the newly incremented project generation!
    orig_fetch_checks = github_worksurface.fetch_pr_checks

    async def _checks_with_concurrent_sync(*args, **kwargs):
        result = await orig_fetch_checks(*args, **kwargs)
        github_worksurface._record_observed_head(ws, proj_a, 81, "ccccccc3333333")
        return result

    monkeypatch.setattr(github_worksurface, "fetch_pr_checks", _checks_with_concurrent_sync)
    superseded = admin_client.get(
        f"/v1/workspaces/{ws}/projects/{proj_a}/github/worksurface",
        params={"issue_number": 42, "pr_number": 81, "force_refresh": "true"},
    )
    assert superseded.status_code == 200
    assert superseded.json()["status"] == "stale_head_quarantined"
    assert superseded.json()["checks"] is None
    assert not any(k[0] == ws and k[1] == proj_a for k in github_worksurface._scoped_cache)
    monkeypatch.setattr(github_worksurface, "fetch_pr_checks", orig_fetch_checks)

    # Explicit pr_number selector (#99) MUST NOT substitute linked PR #81 when #99 is absent!
    missing_pr = admin_client.get(
        f"/v1/workspaces/{ws}/projects/{proj_a}/github/worksurface",
        params={"pr_number": 99, "force_refresh": "true"},
    )
    assert missing_pr.status_code == 200
    assert missing_pr.json()["status"] != "ok"
    assert missing_pr.json()["selected_pr"] is None

    # Revoking binding immediately purges cache and returns unbound_source
    revoked = admin_client.delete(f"/v1/workspaces/{ws}/projects/{proj_a}/github/binding")
    assert revoked.status_code == 200
    assert revoked.json()["revoked"] is True
    after_revoke = admin_client.get(f"/v1/workspaces/{ws}/projects/{proj_a}/github/worksurface")
    assert after_revoke.json()["status"] == "unbound_source"


def test_github_worksurface_routes_error_mappings_and_service_branches(
    admin_client: TestClient,
    authed_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover route error mappings (401/403/404/422/429/502) and service branch arcs."""
    ws = _create_workspace(admin_client, "GH Route Errors WS")
    _add_member(admin_client, ws, "user", "viewer")
    proj = _create_project(ws, "GH Error Proj")
    base = f"/v1/workspaces/{ws}/projects/{proj}/github"

    # Unbound GET /binding, unknown project 404, viewer PUT 403
    r_unbound = admin_client.get(f"{base}/binding")
    assert r_unbound.status_code == 200
    assert r_unbound.json()["bound"] is False
    assert (
        admin_client.get(f"/v1/workspaces/{ws}/projects/proj-missing/github/binding").status_code
        == 404
    )
    assert (
        authed_client.put(
            f"{base}/binding", json={"repo_full_name": "acme/app", "verify_remote": False}
        ).status_code
        == 403
    )

    # PUT /binding error mappings: ValueError -> 422, PermissionError -> 403, GitHubWorksurfaceReadError -> 401/403/429/502
    assert (
        admin_client.put(
            f"{base}/binding", json={"repo_full_name": "bad slug", "verify_remote": False}
        ).status_code
        == 422
    )

    async def _raise_perm(*_a, **_kw):
        raise PermissionError("denied")

    with monkeypatch.context() as mp:
        mp.setattr(github_worksurface, "bind_project_repo", _raise_perm)
        assert (
            admin_client.put(
                f"{base}/binding", json={"repo_full_name": "acme/app", "verify_remote": False}
            ).status_code
            == 403
        )

        for kind, expected_status in [
            ("rate_limited", 429),
            ("disconnected_credential", 401),
            ("restricted_object", 403),
            ("network_error", 502),
        ]:

            async def _raise_gh(*_a, _kind=kind, **_kw):
                raise GitHubWorksurfaceReadError(_kind, f"err:{_kind}")

            mp.setattr(github_worksurface, "bind_project_repo", _raise_gh)
            resp = admin_client.put(
                f"{base}/binding", json={"repo_full_name": "acme/app", "verify_remote": True}
            )
            assert resp.status_code == expected_status

        # DELETE /binding PermissionError -> 403
        mp.setattr(github_worksurface, "revoke_project_binding", _raise_perm)
        assert admin_client.delete(f"{base}/binding").status_code == 403

        # GET /worksurface & POST /adaptive-request error mappings (404 ProjectCompositionDenied, 422 ValueError)
        async def _raise_denied(*_a, **_kw):
            raise project_composition.ProjectCompositionDenied("missing")

        async def _raise_val(*_a, **_kw):
            raise ValueError("bad input")

        mp.setattr(github_worksurface, "read_worksurface", _raise_denied)
        assert admin_client.get(f"{base}/worksurface").status_code == 404
        mp.setattr(github_worksurface, "read_worksurface", _raise_val)
        assert admin_client.get(f"{base}/worksurface").status_code == 422

        mp.setattr(github_worksurface, "resolve_adaptive_request", _raise_denied)
        assert (
            admin_client.post(
                f"{base}/adaptive-request", json={"prompt": "show issues"}
            ).status_code
            == 404
        )
        mp.setattr(github_worksurface, "resolve_adaptive_request", _raise_val)
        assert (
            admin_client.post(
                f"{base}/adaptive-request", json={"prompt": "show issues"}
            ).status_code
            == 422
        )

    # Viewer adaptive-request (can_write=False preview path) + module inference branches
    viewer_adaptive = asyncio.run(
        github_worksurface.resolve_adaptive_request(
            "user", ws, proj, "show failing checks for PR #81", pr_number=81
        )
    )
    assert viewer_adaptive["composed"] is False

    m_chk, cfg_chk, _ = github_worksurface._infer_requested_module(
        "failing checks", issue_number=None, pr_number=9
    )
    assert m_chk == "github-checks" and cfg_chk["pr_number"] == 9
    m_pr, cfg_pr, _ = github_worksurface._infer_requested_module(
        "show pull request diff", issue_number=4, pr_number=9
    )
    assert m_pr == "github-change-inspector" and cfg_pr["tab"] == "diff"
    assert cfg_pr["issue_number"] == 4 and cfg_pr["pr_number"] == 9
    m_iss, cfg_iss, _ = github_worksurface._infer_requested_module(
        "open issues", issue_number=4, pr_number=None
    )
    assert m_iss == "github-issues" and cfg_iss["selected_issue"] == 4

    # Webhook signature, delivery, and invalidation filtering branches
    assert github_worksurface.verify_webhook_signature(b"{}", None, "sec") is False
    assert github_worksurface.verify_webhook_signature(b"{}", "sha1=bad", "sec") is False
    assert github_worksurface._record_delivery(None) is True
    assert (
        github_worksurface.invalidate_from_webhook(delivery_id=None, event="push", payload={})[
            "status"
        ]
        == "ignored"
    )
    github_worksurface.binding_store["corrupt-entry"] = "not-a-dict"
    github_worksurface.binding_store[f"{ws}:{proj}"] = {
        "workspace_id": ws,
        "project_id": proj,
        "repo_full_name": "acme/other",
        "repo_id": 999,
    }
    assert (
        github_worksurface.invalidate_from_webhook(
            delivery_id="d-scope-ws",
            event="issues",
            payload={"repository": {"full_name": "acme/other", "id": 999}},
            scope_workspace_id="ws-other",
        )["status"]
        == "no_matching_binding"
    )
    assert (
        github_worksurface.invalidate_from_webhook(
            delivery_id="d-scope-proj",
            event="issues",
            payload={"repository": {"full_name": "acme/other", "id": 999}},
            scope_workspace_id=ws,
            scope_project_id="proj-other",
        )["status"]
        == "no_matching_binding"
    )
    assert (
        github_worksurface.invalidate_from_webhook(
            delivery_id="d-nomatch",
            event="issues",
            payload={"repository": {"full_name": "acme/unmatched", "id": 123}},
        )["status"]
        == "no_matching_binding"
    )
    inv_no_head = github_worksurface.invalidate_from_webhook(
        delivery_id="d-match-no-head",
        event="issues",
        payload={"repository": {"full_name": "acme/other", "id": 999}},
    )
    assert inv_no_head["status"] == "invalidated"
    assert inv_no_head["head_sha"] is None
