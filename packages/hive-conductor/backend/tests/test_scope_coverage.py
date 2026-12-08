"""Every newly-scoped surface must refuse the zero-permission daily account.

This is the ratchet-clearing counterpart of the enumeration gate: the gate
proved these routes carried no scope; these tests prove the scopes now carried
actually fire. `authed_client` is role="user" with permissions=[] — the
weakest account the app can mint, and until this change it could start
containers, rewrite DAGs, forge audit entries, and execute PM tools.
"""

from __future__ import annotations

import pytest

CASES = [
    ("post", "/v1/containers/build", "containers.control"),
    ("post", "/v1/containers/abc/stop", "containers.control"),
    ("delete", "/v1/containers/abc", "containers.control"),
    ("post", "/v1/dags", "dags.write"),
    ("post", "/v1/dags/some-dag/run", "dags.write"),
    ("put", "/v1/dags/some-dag", "dags.write"),
    ("delete", "/v1/dags/some-dag", "dags.write"),
    ("post", "/v1/optimizer/some-dag/run", "dags.write"),
    ("post", "/v1/schedules", "schedules.write"),
    ("post", "/v1/workspaces/persona-templates", "workspaces.write"),
    ("post", "/v1/workspaces/ws1/members", "workspaces.write"),
    ("delete", "/v1/workspaces/ws1/members/u1", "workspaces.write"),
    ("patch", "/v1/workspaces/ws1", "workspaces.write"),
    ("delete", "/v1/workspaces/ws1", "workspaces.write"),
    ("put", "/v1/workspaces/ws1/tool-bindings", "workspaces.write"),
    ("put", "/v1/workspaces/ws1/agent", "workspaces.write"),
    ("put", "/v1/schedules/s1", "schedules.write"),
    ("delete", "/v1/schedules/s1", "schedules.write"),
    ("put", "/v1/credentials/jira", "credentials.write"),
    ("delete", "/v1/credentials/jira", "credentials.write"),
    ("post", "/v1/evolution/cycle", "rsi.execute"),
    ("post", "/v1/audit", "audit.write"),
    ("post", "/v1/mcp/discover", "mcp.write"),
    ("patch", "/v1/skills/some-skill/toggle", "skills.write"),
    # Referral credit settlement (#2723): only a trusted billing operator may
    # mint rewards or debit another principal's settled balance.
    ("post", "/v1/referrals/settle", "billing.write"),
    ("post", "/v1/referrals/reverse", "billing.write"),
]


@pytest.mark.parametrize(("method", "path", "scope"), CASES)
def test_zero_permission_user_is_refused(authed_client, method, path, scope):
    kwargs = {} if method == "delete" else {"json": {}}
    response = getattr(authed_client, method)(path, **kwargs)
    assert response.status_code == 403, (
        f"{method.upper()} {path} answered {response.status_code} for a "
        f"permissions=[] user; expected 403 requiring {scope!r}"
    )
    assert scope in response.json()["detail"]


def test_product_surface_is_not_gated(authed_client):
    """The exemptions are load-bearing in the other direction: the daily
    account's ordinary flow must NOT 403 at the middleware. 404/422 are fine —
    they prove the request reached the handler."""
    for method, path in [
        ("post", "/v1/tasks"),
        ("post", "/v1/memory/entries"),
        ("post", "/v1/chat/sessions"),
        ("put", "/v1/dashboard/layout"),
        ("post", "/v1/workspaces"),
        # Workspace Home (#1048): the member's presentation surface — saving
        # the layout and dismissing adaptive content are ordinary daily-account
        # flows. Membership and viewer-role refusals live in the routes.
        ("put", "/v1/workspaces/ws1/home/layout"),
        ("post", "/v1/workspaces/ws1/home/adaptive/dismiss"),
        ("post", "/v1/workspaces/ws1/home/adaptive/compose"),
        ("post", "/v1/workspaces/ws1/home/regions/r1/pin"),
    ]:
        response = getattr(authed_client, method)(path, json={})
        assert response.status_code != 403, (
            f"{method.upper()} {path} 403'd — product surface must stay "
            "reachable for the daily account"
        )


def test_attention_dismiss_is_gated_by_dags_write_not_workspaces_write(
    authed_client,
) -> None:
    """Attention dismiss is exempt from middleware workspaces.write so the
    route's dags.write check (matching GET /attention) can fire (#1049)."""
    post = authed_client.post(
        "/v1/workspaces/ws1/attention/dismiss",
        json={"sourceKind": "hitl_node_run", "sourceId": "x", "action": "dismiss"},
    )
    assert post.status_code == 403
    assert "dags.write" in post.json()["detail"]
    assert "workspaces.write" not in post.json()["detail"]

    delete = authed_client.delete(
        "/v1/workspaces/ws1/attention/dismiss",
        params={"sourceKind": "hitl_node_run", "sourceId": "x"},
    )
    assert delete.status_code == 403
    assert "dags.write" in delete.json()["detail"]
    assert "workspaces.write" not in delete.json()["detail"]
