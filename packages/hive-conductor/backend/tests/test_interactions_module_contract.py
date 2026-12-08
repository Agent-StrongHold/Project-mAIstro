"""Contract the interaction-management UI and modules depend on (#2722 A9).

Same posture as the approvals UI contract: the SPA may only ride the shared
canonical doors, the `core.interactions` module may only resolve governed
seams whose paths exist on the real routers, and interaction management must
stay contextual — no new primary subsystem tab, no Home region, no private
store.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from main import app
from services.module_registry import GOVERNED_SEAMS, default_registry

_REPO_ROOT = Path(__file__).resolve().parents[4]
_UI_LIB = _REPO_ROOT / "packages/hive-conductor/frontend/src/lib/interactions.ts"
_UI_PAGE = _REPO_ROOT / "packages/hive-conductor/frontend/src/pages/Attention.tsx"
_UI_APP = _REPO_ROOT / "packages/hive-conductor/frontend/src/App.tsx"


def test_core_interactions_module_is_registered_and_project_scoped() -> None:
    registry = default_registry()
    assert "core.interactions" in registry.module_ids()
    module = registry.get("core.interactions")
    assert module.provenance == "first-party"
    (representation,) = module.representations
    # Contextual only: no Home region host, so interaction management can
    # never become a Home composition region or a new primary subsystem tab.
    assert representation.hosts == ("project",)
    assert "home" not in representation.hosts


def test_interaction_actions_resolve_to_canonical_seams() -> None:
    from maistro.identity import Principal

    registry = default_registry()
    admin = Principal(user_id="admin-user", roles=frozenset({"admin"}))
    expected = {
        "answer_interaction": "hitl.answer",
        "remind_interaction": "interactions.remind",
        "reassign_interaction": "hitl.reassign",
        "cancel_interaction": "hitl.cancel",
    }
    for action_id, seam in expected.items():
        resolved = registry.resolve_action("core.interactions", action_id, admin)
        assert resolved.ref_kind == "service"
        assert resolved.service_seam == seam
        assert resolved.reauthorized is True
        assert resolved.handler and ":" in resolved.handler


def test_interaction_seam_paths_exist_on_the_live_routers() -> None:
    """A governed seam naming a path no router serves would be a dead door."""
    print("ROUTES", len(app.routes))
    live_paths: set[str] = set()

    def _walk(routes: Any, prefix: str = "") -> None:
        # Newer FastAPI keeps each included router as an `_IncludedRouter`
        # that applies its prefix at match time, so the live path is the
        # include prefix plus the inner route path.
        for route in routes:
            path = getattr(route, "path", None)
            methods = getattr(route, "methods", None)
            if path and methods:
                for method in methods:
                    live_paths.add(f"{method} {prefix}{path}")
                continue
            context = getattr(route, "include_context", None)
            nested = getattr(route, "original_router", None)
            if nested is not None:
                _walk(getattr(nested, "routes", ()), prefix + str(getattr(context, "prefix", "")))

    _walk(app.routes)

    for seam_name in ("hitl.answer", "hitl.cancel", "hitl.reassign", "interactions.remind"):
        seam = GOVERNED_SEAMS[seam_name]
        live = f"{seam.method} {seam.path}"
        assert live in live_paths, f"seam {seam_name} names an un-served path: {live}"


def test_module_registry_routes_hitl_through_the_door_not_a_second_surface() -> None:
    answer = GOVERNED_SEAMS["hitl.answer"]
    reassign = GOVERNED_SEAMS["hitl.reassign"]
    assert answer.handler == "routes.hitl:answer_human_work"
    assert reassign.handler == "routes.hitl:reassign_human_work"
    # Reassignment revokes through the store, not a second revocation route.
    assert reassign.path == "/v1/hitl/{run_id}/{node_id}/reassign"


def test_ui_lib_rides_the_shared_doors_only() -> None:
    lib = _UI_LIB.read_text(encoding="utf-8")
    assert "interactions/${encodeURIComponent(runId)}/${encodeURIComponent(nodeId)}/remind" in lib
    assert "/v1/hitl/${encodeURIComponent(runId)}/${encodeURIComponent(nodeId)}/reassign" in lib
    assert "interactionsPath" in lib
    # No private authority, no client-side lifecycle store.
    assert "localStorage" not in lib
    assert "indexedDB" not in lib


def test_attention_page_reuses_the_interaction_lib_and_no_new_tab_appears() -> None:
    page = _UI_PAGE.read_text(encoding="utf-8")
    assert 'from "../lib/interactions"' in page

    app_tsx = _UI_APP.read_text(encoding="utf-8")
    # No new primary subsystem tab: no /interactions route, no lazy page,
    # no nav entry — management stays contextual inside Attention and the
    # project-scoped core.interactions module host.
    assert 'path="interactions"' not in app_tsx
    assert "pages/Interactions" not in app_tsx


def test_anonymous_cannot_read_or_remind_interactions() -> None:
    anon = TestClient(app)
    assert anon.get("/v1/workspaces/ws-x/interactions").status_code == 401
    assert anon.post("/v1/workspaces/ws-x/interactions/run-x/ask/remind").status_code == 401


def test_foreign_workspace_reads_and_reminds_fail_closed(admin_client: TestClient) -> None:
    """Missing and foreign Workspaces are one answer, and reminders re-read."""
    missing = "does-not-exist-interactions"
    read = admin_client.get(f"/v1/workspaces/{missing}/interactions")
    assert read.status_code == 404
    remind = admin_client.post(f"/v1/workspaces/{missing}/interactions/run-x/ask/remind")
    assert remind.status_code == 404


def test_remind_of_a_foreign_interaction_is_not_an_existence_oracle(
    admin_client: TestClient,
) -> None:
    r = admin_client.post("/v1/workspaces/ws-x/interactions/run-x/ask/remind")
    assert r.status_code == 404
