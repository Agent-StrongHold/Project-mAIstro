"""Nested worksurface views and fixed/adaptive editing layout tests (#2806).

Covers AC1-AC5 of issue #2806 over the real canonical Workspace authority,
real canonical Project scope store, and real `services.home_layouts` store:

- AC1: stable view IDs (`wv-*`, never derived from labels), idempotent
  migration from one legacy Project composition to one initial Overview view,
  missing-view 404 with explicit recovery, region constraints (`slot_role`,
  `adaptive_slot`, `col_span`, `min_cols`), view lifecycle (create, rename,
  duplicate, reorder, close/reopen, delete).
- AC2: personal by default (two users customize independently), owner-only
  baseline publish with sanitized diff (excludes temporary adaptive items,
  drafts/selection/chat/grants), new baseline never silently overwrites a
  personal arrangement, explicit opt-in adopt.
- AC3: Lock maps to protected pin invariant; Agent `compose_adaptive` cannot
  overwrite, move, resize, configure, or evict locked adaptive slots or fixed
  panels; 2-slot adaptive capacity refuses without eviction; clear expires
  unlocked temporary slots only.
- AC4: expected revision 409 with stored state, idempotency replay after lost
  response, SQLite restart durability, anonymous 401 / non-member 404 /
  foreign-project 404 / viewer 403 / unknown-module 422.
- AC5: two views referencing the same canonical resource with independent
  configurations and live `widget-data` reads without duplicating assets.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import stores
from fastapi.testclient import TestClient
from main import app
from pydantic import ValidationError
from services import home_layouts, home_projections, worksurface_views

pytestmark = pytest.mark.usefixtures("chat_run_spine")


@pytest.fixture(autouse=True)
def _clean_state():
    for store in (home_layouts.layout_store, home_projections.dismissal_store):
        for key in list(store.keys()):
            store.pop(key, None)
    yield
    for store in (home_layouts.layout_store, home_projections.dismissal_store):
        for key in list(store.keys()):
            store.pop(key, None)


@pytest.fixture
def anon() -> TestClient:
    return TestClient(app)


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


def _views_base(ws: str, project: str) -> str:
    return f"/v1/workspaces/{ws}/projects/{project}/composition/views"


def _create_backlog_item(client: TestClient, ws: str, title: str) -> str:
    r = client.post(
        "/v1/backlog", json={"title": title, "workspace_id": ws, "source": "user request"}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# Fail-closed authorization (#2806 AC4)
# ---------------------------------------------------------------------------


def test_worksurface_views_fail_closed_authorization(
    admin_client: TestClient, authed_client: TestClient, anon: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface auth WS")
    other_ws = _create_workspace(admin_client, "Worksurface other WS")
    project = _create_project(ws, "Auth project")
    foreign_project = _create_project(other_ws, "Foreign project")
    base = _views_base(ws, project)

    # Anonymous -> 401
    assert anon.get(base).status_code == 401
    assert anon.post(base, json={"title": "Production"}).status_code == 401
    assert anon.get(f"{base}/wv-overview").status_code == 401
    assert anon.post(f"{base}/baseline/publish", json={}).status_code == 401

    # Non-member -> 404 (no existence oracle)
    assert authed_client.get(base).status_code == 404
    assert authed_client.post(base, json={"title": "Production"}).status_code == 404

    # Foreign project in another workspace -> 404
    assert admin_client.get(_views_base(ws, foreign_project)).status_code == 404
    assert (
        admin_client.post(_views_base(ws, foreign_project), json={"title": "X"}).status_code == 404
    )

    # Viewer member -> reads 200, writes 403
    _add_member(admin_client, ws, "user", "viewer")
    assert authed_client.get(base).status_code == 200
    assert authed_client.get(f"{base}/wv-overview").status_code == 200
    assert authed_client.get(f"{base}/baseline/diff").status_code == 200
    assert authed_client.post(base, json={"title": "Blocked"}).status_code == 403
    assert (
        authed_client.post(f"{base}/wv-overview/regions", json={"module": "note"}).status_code
        == 403
    )
    assert (
        authed_client.post(f"{base}/wv-overview/adaptive/compose", json={"regions": []}).status_code
        == 403
    )
    assert authed_client.post(f"{base}/baseline/publish", json={}).status_code == 403


# ---------------------------------------------------------------------------
# AC1: Stable view IDs, idempotent migration, missing-view recovery, lifecycle
# ---------------------------------------------------------------------------


def test_idempotent_legacy_migration_and_missing_view_recovery(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface migration WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Migrated project")
    item_id = _create_backlog_item(authed_client, ws, "Legacy canonical item")
    backlog_count_before = len(stores.backlog_items)

    # Create one pre-existing single Project composition (legacy shape).
    legacy_add = authed_client.post(
        f"/v1/workspaces/{ws}/projects/{project}/composition/regions",
        json={
            "module": "backlog-card",
            "resourceType": "backlog_item",
            "resourceId": item_id,
            "config": {"show_dependencies": True},
            "pinned": True,
        },
    )
    assert legacy_add.status_code == 200, legacy_add.text
    legacy_region_id = legacy_add.json()["regions"][0]["id"]

    # Repeated view reads migrate idempotently to one initial Overview view.
    base = _views_base(ws, project)
    first = authed_client.get(base).json()
    second = authed_client.get(base).json()
    assert [v["view_id"] for v in first["views"]] == ["wv-overview"]
    assert [v["view_id"] for v in second["views"]] == ["wv-overview"]
    assert first["views"][0]["title"] == "Overview"
    assert len(stores.backlog_items) == backlog_count_before  # zero duplicated assets

    # The migrated initial view carries the legacy region intact.
    view_detail = authed_client.get(f"{base}/wv-overview").json()
    assert len(view_detail["regions"]) == 1
    assert view_detail["regions"][0]["id"] == legacy_region_id
    assert view_detail["regions"][0]["resource_id"] == item_id
    assert view_detail["regions"][0]["pinned"] is True
    assert view_detail["regions"][0]["slot_role"] == "fixed"

    # Missing view returns 404 with explicit recovery payload (never another Project).
    missing = authed_client.get(f"{base}/wv-does-not-exist")
    assert missing.status_code == 404
    detail = missing.json()["detail"]
    assert detail["view_id"] == "wv-does-not-exist"
    assert detail["recovery"] == "select_available_view"


def test_view_lifecycle_stable_ids_no_starter_modules_and_assets_untouched(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface lifecycle WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Lifecycle project")
    item_id = _create_backlog_item(admin_client, ws, "Protected asset")
    base = _views_base(ws, project)

    # Create a new view -> stable wv-* id not derived from title, empty (no starter modules).
    created = authed_client.post(base, json={"title": "Production Cut", "expectedRevision": 0})
    assert created.status_code == 200, created.text
    body = created.json()
    prod_id = body["view_id"]
    assert prod_id.startswith("wv-")
    assert "production" not in prod_id.lower()
    prod_detail = authed_client.get(f"{base}/{prod_id}").json()
    assert prod_detail["regions"] == []  # no unrequested starter modules

    # Add a bound card on Production Cut.
    added = authed_client.post(
        f"{base}/{prod_id}/regions",
        json={
            "module": "backlog-card",
            "resourceType": "backlog_item",
            "resourceId": item_id,
            "slotRole": "fixed",
            "colSpan": 6,
            "minCols": 3,
            "expectedRevision": 0,
        },
    )
    assert added.status_code == 200, added.text
    assert added.json()["regions"][0]["col_span"] == 6
    assert added.json()["regions"][0]["min_cols"] == 3

    # Rename keeps the exact same view_id and layout!
    views_rev = body["revision"]
    renamed = authed_client.post(
        f"{base}/{prod_id}/rename",
        json={"title": "Rough Cut 02", "expectedRevision": views_rev},
    )
    assert renamed.status_code == 200, renamed.text
    views_rev = renamed.json()["revision"]
    assert any(
        v["view_id"] == prod_id and v["title"] == "Rough Cut 02" for v in renamed.json()["views"]
    )
    assert len(authed_client.get(f"{base}/{prod_id}").json()["regions"]) == 1

    # Duplicate creates a new view_id with fresh wi-* instance id referencing the SAME canonical item.
    dup = authed_client.post(
        f"{base}/{prod_id}/duplicate",
        json={"title": "Review Cut", "expectedRevision": views_rev},
    )
    assert dup.status_code == 200, dup.text
    dup_id = dup.json()["view_id"]
    views_rev = dup.json()["revision"]
    assert dup_id != prod_id
    dup_regions = authed_client.get(f"{base}/{dup_id}").json()["regions"]
    assert len(dup_regions) == 1
    assert dup_regions[0]["resource_id"] == item_id
    assert dup_regions[0]["id"] != added.json()["regions"][0]["id"]

    # Reorder moves Review Cut to position 0.
    reordered = authed_client.post(
        f"{base}/{dup_id}/reorder",
        json={"order": 0, "expectedRevision": views_rev},
    )
    assert reordered.status_code == 200, reordered.text
    views_rev = reordered.json()["revision"]
    assert [v["view_id"] for v in reordered.json()["views"]] == [dup_id, "wv-overview", prod_id]

    # Close hides without deleting layout or assets; Reopen restores it.
    closed = authed_client.post(
        f"{base}/{dup_id}/close",
        json={"hidden": True, "expectedRevision": views_rev},
    )
    assert closed.status_code == 200, closed.text
    views_rev = closed.json()["revision"]
    assert next(v for v in closed.json()["views"] if v["view_id"] == dup_id)["hidden"] is True
    assert len(authed_client.get(f"{base}/{dup_id}").json()["regions"]) == 1

    reopened = authed_client.post(
        f"{base}/{dup_id}/close",
        json={"hidden": False, "expectedRevision": views_rev},
    )
    assert reopened.status_code == 200, reopened.text
    assert next(v for v in reopened.json()["views"] if v["view_id"] == dup_id)["hidden"] is False

    # Delete removes presentation view only (admin holds workspaces.write for DELETE per #2667).
    # Create a view for admin first and delete it, proving canonical item survives untouched.
    admin_v = admin_client.post(base, json={"title": "Disposable"}).json()
    deleted = admin_client.delete(
        f"{base}/{admin_v['view_id']}?expectedRevision={admin_v['revision']}"
    )
    assert deleted.status_code == 200, deleted.text
    assert all(v["view_id"] != admin_v["view_id"] for v in deleted.json()["views"])
    assert stores.backlog_items[item_id].title == "Protected asset"


def test_region_constraints_enforce_min_cols_and_12_column_bounds(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface constraints WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Constraints project")
    base = _views_base(ws, project)

    # Fixed panel with colSpan > 9 refused (422).
    bad_fixed = authed_client.post(
        f"{base}/wv-overview/regions",
        json={"module": "note", "slotRole": "fixed", "colSpan": 10},
    )
    assert bad_fixed.status_code == 422

    # Adaptive panel with colSpan > 3 refused (422).
    bad_adaptive = authed_client.post(
        f"{base}/wv-overview/regions",
        json={"module": "note", "slotRole": "adaptive", "colSpan": 4},
    )
    assert bad_adaptive.status_code == 422

    # Valid fixed panel with minCols=4, colSpan=6; resizing below minCols refused (422).
    ok = authed_client.post(
        f"{base}/wv-overview/regions",
        json={"module": "note", "slotRole": "fixed", "colSpan": 6, "minCols": 4},
    )
    assert ok.status_code == 200, ok.text
    rid = ok.json()["regions"][0]["id"]
    rev = ok.json()["revision"]

    too_small = authed_client.post(
        f"{base}/wv-overview/regions/{rid}/resize",
        json={"colSpan": 3, "expectedRevision": rev},
    )
    assert too_small.status_code == 422

    # Valid resize to full 9-column lower editor succeeds.
    wide = authed_client.post(
        f"{base}/wv-overview/regions/{rid}/resize",
        json={"colSpan": 9, "expectedRevision": rev},
    )
    assert wide.status_code == 200, wide.text
    assert wide.json()["regions"][0]["col_span"] == 9
    assert wide.json()["regions"][0]["size"] == "2"


# ---------------------------------------------------------------------------
# AC2: Personal by default, authorized baseline publish with diff, no silent overwrite
# ---------------------------------------------------------------------------


def test_personal_views_isolated_and_baseline_publish_never_overwrites_personal(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface ownership WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Shared project")
    base = _views_base(ws, project)

    # Admin (owner) creates a "Production" view with a fixed panel AND a temporary adaptive panel.
    owner_v = admin_client.post(base, json={"title": "Production"}).json()
    owner_prod_id = owner_v["view_id"]
    r_fix = admin_client.post(
        f"{base}/{owner_prod_id}/regions",
        json={
            "module": "note",
            "config": {"text": "Baseline fixed"},
            "slotRole": "fixed",
            "pinned": True,
        },
    )
    assert r_fix.status_code == 200, r_fix.text
    r_temp = admin_client.post(
        f"{base}/{owner_prod_id}/regions",
        json={"module": "run-list", "slotRole": "adaptive", "temporary": True},
    )
    assert r_temp.status_code == 200, r_temp.text

    # Daily user ("user", editor) does NOT see owner's private views; customizes independently.
    user_initial = authed_client.get(base).json()
    assert [v["view_id"] for v in user_initial["views"]] == ["wv-overview"]
    user_custom = authed_client.post(base, json={"title": "My Review"}).json()
    user_custom_id = user_custom["view_id"]

    # Editor (non-owner) cannot publish baseline -> 403.
    assert authed_client.post(f"{base}/baseline/publish", json={}).status_code == 403

    # Owner previews baseline diff: temporary adaptive panel is excluded!
    diff = admin_client.get(f"{base}/baseline/diff").json()
    assert diff["hasChanges"] is True
    prod_added = next(v for v in diff["addedViews"] if v["view_id"] == owner_prod_id)
    assert prod_added["region_count"] == 1  # temporary adaptive item excluded
    assert "temporary_adaptive" in diff["excludedFromBaseline"]

    # Owner publishes baseline.
    published = admin_client.post(f"{base}/baseline/publish", json={"expectedBaselineRevision": 0})
    assert published.status_code == 200, published.text
    assert published.json()["baselineRevision"] == 1

    # User's personal arrangement was NOT overwritten; user sees hasNewerBaseline=True!
    user_after = authed_client.get(base).json()
    assert user_custom_id in {v["view_id"] for v in user_after["views"]}
    assert owner_prod_id not in {v["view_id"] for v in user_after["views"]}
    assert user_after["baseline"]["hasNewerBaseline"] is True
    assert user_after["baseline"]["revision"] == 1

    # User may explicitly opt in to adopt the baseline.
    adopted = authed_client.post(
        f"{base}/baseline/adopt",
        json={"expectedRevision": user_after["revision"]},
    )
    assert adopted.status_code == 200, adopted.text
    assert owner_prod_id in {v["view_id"] for v in adopted.json()["views"]}
    assert adopted.json()["baseline"]["hasNewerBaseline"] is False
    # Temporary adaptive panel was NOT in the published baseline!
    adopted_prod = authed_client.get(f"{base}/{owner_prod_id}").json()
    assert len(adopted_prod["regions"]) == 1
    assert adopted_prod["regions"][0]["config"] == {"text": "Baseline fixed"}


# ---------------------------------------------------------------------------
# AC3: Lock -> protected pin invariant, 2 adaptive slots, no eviction, clear
# ---------------------------------------------------------------------------


def test_lock_protects_adaptive_slots_and_fixed_panels_from_agent_compose(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface lock WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Lock project")
    item_id = _create_backlog_item(authed_client, ws, "Locked item")
    base = _views_base(ws, project)
    view_url = f"{base}/wv-overview"

    # Place one fixed panel on main area.
    fixed_res = authed_client.post(
        f"{view_url}/regions",
        json={
            "module": "backlog-card",
            "resourceType": "backlog_item",
            "resourceId": item_id,
            "config": {"show_dependencies": True},
            "slotRole": "fixed",
            "colSpan": 6,
            "pinned": True,
        },
    )
    assert fixed_res.status_code == 200, fixed_res.text
    fixed_id = fixed_res.json()["regions"][0]["id"]
    rev = fixed_res.json()["revision"]

    # Agent composes 2 temporary adaptive suggestions into the 2 rail slots.
    composed = authed_client.post(
        f"{view_url}/adaptive/compose",
        json={
            "expectedRevision": rev,
            "regions": [
                {
                    "id": "adapt-1",
                    "kind": "runs",
                    "module": "run-list",
                    "slot_role": "adaptive",
                    "adaptive_slot": 0,
                    "temporary": True,
                    "config": {"limit": 5, "only_failed": True},
                },
                {
                    "id": "adapt-2",
                    "kind": "attention",
                    "module": "attention-inbox",
                    "slot_role": "adaptive",
                    "adaptive_slot": 1,
                    "temporary": True,
                },
            ],
        },
    )
    assert composed.status_code == 200, composed.text
    rev = composed.json()["revision"]
    by_id = {r["id"]: r for r in composed.json()["regions"]}
    assert fixed_id in by_id and "adapt-1" in by_id and "adapt-2" in by_id
    assert by_id["adapt-1"]["temporary"] is True

    # User clicks Lock on adaptive slot 0 (`pinned=True`) -> clears temporary, maps to protected pin!
    locked = authed_client.post(
        f"{view_url}/regions/adapt-1/pin",
        json={"pinned": True, "expectedRevision": rev},
    )
    assert locked.status_code == 200, locked.text
    rev = locked.json()["revision"]
    assert locked.json()["region"]["pinned"] is True
    assert locked.json()["region"]["temporary"] is False

    # Agent tries to overwrite locked slot 0 -> 403 PinnedRegionWriteError!
    overwrite_slot0 = authed_client.post(
        f"{view_url}/adaptive/compose",
        json={
            "expectedRevision": rev,
            "regions": [
                {
                    "id": "agent-intruder",
                    "kind": "goals",
                    "module": "goal-list",
                    "slot_role": "adaptive",
                    "adaptive_slot": 0,
                }
            ],
        },
    )
    assert overwrite_slot0.status_code == 403

    # Agent CAN replace the unlocked slot 1 while locked slot 0 and fixed panel survive byte-for-byte!
    replace_slot1 = authed_client.post(
        f"{view_url}/adaptive/compose",
        json={
            "expectedRevision": rev,
            "regions": [
                {
                    "id": "agent-fresh",
                    "kind": "goals",
                    "module": "goal-list",
                    "slot_role": "adaptive",
                    "temporary": True,
                }
            ],
        },
    )
    assert replace_slot1.status_code == 200, replace_slot1.text
    rev = replace_slot1.json()["revision"]
    after = {r["id"]: r for r in replace_slot1.json()["regions"]}
    assert fixed_id in after and after[fixed_id]["col_span"] == 6
    assert "adapt-1" in after and after["adapt-1"]["pinned"] is True
    assert after["adapt-1"]["adaptive_slot"] == 0
    assert after["adapt-1"]["config"] == {"limit": 5, "only_failed": True}
    assert "agent-fresh" in after and after["agent-fresh"]["adaptive_slot"] == 1
    assert "adapt-2" not in after

    # Lock slot 1 too -> now 2/2 adaptive slots are locked; Agent compose MUST refuse (never evict!).
    lock_slot1 = authed_client.post(
        f"{view_url}/regions/agent-fresh/pin",
        json={"pinned": True, "expectedRevision": rev},
    )
    assert lock_slot1.status_code == 200, lock_slot1.text
    rev = lock_slot1.json()["revision"]

    full_refusal = authed_client.post(
        f"{view_url}/adaptive/compose",
        json={
            "expectedRevision": rev,
            "regions": [
                {
                    "id": "agent-overflow",
                    "kind": "note",
                    "module": "note",
                    "slot_role": "adaptive",
                }
            ],
        },
    )
    assert full_refusal.status_code == 403

    # Unlock slot 1, then Clear unlocked adaptive -> drops slot 1 only, keeps locked slot 0 + fixed!
    unlock_slot1 = authed_client.post(
        f"{view_url}/regions/agent-fresh/pin",
        json={"pinned": False, "expectedRevision": rev},
    )
    assert unlock_slot1.status_code == 200, unlock_slot1.text
    rev = unlock_slot1.json()["revision"]

    cleared = authed_client.post(
        f"{view_url}/adaptive/clear",
        json={"expectedRevision": rev},
    )
    assert cleared.status_code == 200, cleared.text
    kept_ids = {r["id"] for r in cleared.json()["regions"]}
    assert kept_ids == {fixed_id, "adapt-1"}


# ---------------------------------------------------------------------------
# AC4: Revision conflicts, idempotency replay, SQLite restart durability
# ---------------------------------------------------------------------------


def test_stale_revision_conflict_and_idempotency_replay_after_lost_response(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface conflict WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Conflict project")
    base = _views_base(ws, project)

    # First create with an idempotency key succeeds.
    first = authed_client.post(
        base,
        json={"title": "Review", "expectedRevision": 0, "idempotencyKey": "req-view-1"},
    )
    assert first.status_code == 200, first.text
    first_id = first.json()["view_id"]
    first_rev = first.json()["revision"]

    # Simulated lost response: client retries exact same request -> replays cleanly, no duplicate!
    retry = authed_client.post(
        base,
        json={"title": "Review", "expectedRevision": 0, "idempotencyKey": "req-view-1"},
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["revision"] == first_rev
    assert len(retry.json()["views"]) == 2

    # Reusing the same idempotencyKey with a DIFFERENT payload -> 422 refusal!
    mismatch = authed_client.post(
        base,
        json={"title": "Different", "expectedRevision": 0, "idempotencyKey": "req-view-1"},
    )
    assert mismatch.status_code == 422

    # Simultaneous device sending stale expectedRevision=0 without matching key -> 409 carrying stored views!
    stale_view = authed_client.post(
        base,
        json={"title": "Concurrent", "expectedRevision": 0},
    )
    assert stale_view.status_code == 409
    assert stale_view.json()["detail"]["revision"] == first_rev

    # Layout-level idempotency & stale revision conflict on a view.
    r1 = authed_client.post(
        f"{base}/{first_id}/regions",
        json={
            "module": "note",
            "config": {"text": "Saved once"},
            "expectedRevision": 0,
            "idempotencyKey": "req-add-1",
        },
    )
    assert r1.status_code == 200, r1.text
    r1_rev = r1.json()["revision"]
    r1_retry = authed_client.post(
        f"{base}/{first_id}/regions",
        json={
            "module": "note",
            "config": {"text": "Saved once"},
            "expectedRevision": 0,
            "idempotencyKey": "req-add-1",
        },
    )
    assert r1_retry.status_code == 200
    assert r1_retry.json()["revision"] == r1_rev
    assert len(r1_retry.json()["regions"]) == 1

    # Stale layout save returns 409 carrying the current server revision & regions.
    stale_layout = authed_client.put(
        f"{base}/{first_id}/layout",
        json={"regions": [], "expectedRevision": 0},
    )
    assert stale_layout.status_code == 409
    assert stale_layout.json()["detail"]["revision"] == r1_rev
    assert len(stale_layout.json()["detail"]["regions"]) == 1

    # Unknown/revoked module fails closed with 422.
    bad_mod = authed_client.post(
        f"{base}/{first_id}/regions",
        json={"module": "revoked-extension-widget"},
    )
    assert bad_mod.status_code == 422


def test_worksurface_views_and_locks_survive_real_sqlite_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services.model_store import JsonStore

    from maistro.state import PersistedStore, State

    db = tmp_path / "worksurface-views.db"

    first = State(db_path=str(db))
    persisted = PersistedStore(first)
    persisted.initialize()
    before = JsonStore(home_layouts.STORE_NAME, persisted)
    before.initialize()
    monkeypatch.setattr(home_layouts, "_store", lambda: before)

    created, _rec = worksurface_views.create_view(
        "ws-restart", "proj-restart", owner_id="alice", title="Production"
    )
    scope = worksurface_views.view_layout_scope_for_write(
        "ws-restart", "proj-restart", created.view_id, owner_id="alice"
    )
    home_layouts.add_region(
        scope,
        module="run-list",
        slot_role="adaptive",
        adaptive_slot=0,
        pinned=True,
        config={"limit": 4, "only_failed": True},
    )
    worksurface_views.publish_baseline("ws-restart", "proj-restart", owner_id="alice")
    first.flush()
    first.close()

    second = State(db_path=str(db))
    reopened = PersistedStore(second)
    reopened.initialize()
    after = JsonStore(home_layouts.STORE_NAME, reopened)
    after.initialize()
    monkeypatch.setattr(home_layouts, "_store", lambda: after)
    try:
        listing = worksurface_views.list_views("ws-restart", "proj-restart", owner_id="alice")
        detail = worksurface_views.get_view(
            "ws-restart", "proj-restart", created.view_id, owner_id="alice"
        )
    finally:
        second.close()

    assert [v["title"] for v in listing["views"]] == ["Overview", "Production"]
    assert listing["baseline"]["revision"] == 1
    assert len(detail["regions"]) == 1
    assert detail["regions"][0]["pinned"] is True
    assert detail["regions"][0]["adaptive_slot"] == 0
    assert detail["regions"][0]["config"] == {"limit": 4, "only_failed": True}


# ---------------------------------------------------------------------------
# AC5: Two views of the same canonical object with independent configurations
# ---------------------------------------------------------------------------


def test_two_views_render_same_canonical_resource_with_independent_configs(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface ac5 WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Dual-view project")
    item_id = _create_backlog_item(authed_client, ws, "Shared canonical backlog item")
    base = _views_base(ws, project)

    review_v = authed_client.post(base, json={"title": "Review"}).json()
    review_id = review_v["view_id"]

    # Bind the SAME canonical backlog item in Overview (show_dependencies=False)
    # and in Review (show_dependencies=True).
    v1 = authed_client.post(
        f"{base}/wv-overview/regions",
        json={
            "module": "backlog-card",
            "resourceType": "backlog_item",
            "resourceId": item_id,
            "config": {"show_dependencies": False},
            "slotRole": "fixed",
        },
    )
    v2 = authed_client.post(
        f"{base}/{review_id}/regions",
        json={
            "module": "backlog-card",
            "resourceType": "backlog_item",
            "resourceId": item_id,
            "config": {"show_dependencies": True},
            "slotRole": "fixed",
        },
    )
    assert v1.status_code == 200 and v2.status_code == 200
    inst1 = v1.json()["regions"][0]["id"]
    inst2 = v2.json()["regions"][0]["id"]
    assert inst1 != inst2

    # Both views keep independent configs while reading live canonical data.
    assert authed_client.get(f"{base}/wv-overview").json()["regions"][0]["config"] == {
        "show_dependencies": False
    }
    assert authed_client.get(f"{base}/{review_id}").json()["regions"][0]["config"] == {
        "show_dependencies": True
    }
    data1 = authed_client.get(f"{base}/wv-overview/widget-data/{inst1}").json()
    data2 = authed_client.get(f"{base}/{review_id}/widget-data/{inst2}").json()
    assert data1["status"] == "ok" and data2["status"] == "ok"
    assert data1["data"]["item"]["id"] == item_id
    assert data2["data"]["item"]["id"] == item_id


def test_view_region_controls_guardrails_and_fresh_user_baseline_seeding(
    admin_client: TestClient, authed_client: TestClient
) -> None:
    ws = _create_workspace(admin_client, "Worksurface guardrails WS")
    _add_member(admin_client, ws, "user", "editor")
    project = _create_project(ws, "Guardrails project")
    base = _views_base(ws, project)

    # Cannot close the only visible view; cannot delete the only view; cannot adopt absent baseline.
    assert authed_client.post(f"{base}/wv-overview/close", json={"hidden": True}).status_code == 422
    assert admin_client.delete(f"{base}/wv-overview").status_code == 422
    assert authed_client.post(f"{base}/baseline/adopt", json={}).status_code == 422

    # Configure, move, and delete region on a view + widget-data honest refusals.
    a = admin_client.post(
        f"{base}/wv-overview/regions",
        json={"module": "note", "config": {"text": "first"}, "slotRole": "fixed", "colSpan": 3},
    ).json()
    first_id = a["regions"][0]["id"]
    b = admin_client.post(
        f"{base}/wv-overview/regions",
        json={
            "module": "note",
            "config": {"text": "second"},
            "slotRole": "fixed",
            "colSpan": 6,
            "expectedRevision": a["revision"],
        },
    ).json()
    second_id = b["regions"][1]["id"]

    cfg = admin_client.post(
        f"{base}/wv-overview/regions/{first_id}/configure",
        json={"config": {"text": "updated"}, "expectedRevision": b["revision"]},
    )
    assert cfg.status_code == 200, cfg.text
    moved = admin_client.post(
        f"{base}/wv-overview/regions/{second_id}/move",
        json={"position": 0, "expectedRevision": cfg.json()["revision"]},
    )
    assert moved.status_code == 200, moved.text
    assert [r["id"] for r in moved.json()["regions"]] == [second_id, first_id]

    # Widget data on unbound note -> unsupported; missing instance -> 404; missing view -> 404.
    assert (
        admin_client.get(f"{base}/wv-overview/widget-data/{first_id}").json()["status"]
        == "unsupported"
    )
    assert admin_client.get(f"{base}/wv-overview/widget-data/wi-missing").status_code == 404
    assert admin_client.get(f"{base}/wv-missing/widget-data/{first_id}").status_code == 404

    removed = admin_client.delete(
        f"{base}/wv-overview/regions/{second_id}?expectedRevision={moved.json()['revision']}"
    )
    assert removed.status_code == 200, removed.text
    assert [r["id"] for r in removed.json()["regions"]] == [first_id]

    # Owner publishes baseline; untouched user ("user") starts from that baseline!
    pub = admin_client.post(f"{base}/baseline/publish", json={})
    assert pub.status_code == 200, pub.text
    fresh_user_overview = authed_client.get(f"{base}/wv-overview").json()
    assert len(fresh_user_overview["regions"]) == 1
    assert fresh_user_overview["regions"][0]["config"] == {"text": "updated"}


def test_home_region_layout_scope_and_adaptive_slot_validation() -> None:
    """Cover HomeRegion, HomeLayout, CompositionScope, and _pick_adaptive_slot invariants."""
    with pytest.raises(ValidationError, match="adaptive_slot requires"):
        home_layouts.HomeRegion(
            id="r1", kind="note", resource_type="none", slot_role="fixed", adaptive_slot=0
        )
    with pytest.raises(ValidationError, match="cannot be smaller than min_cols"):
        home_layouts.HomeRegion(
            id="r1", kind="note", resource_type="none", slot_role="fixed", col_span=2, min_cols=4
        )
    with pytest.raises(ValidationError, match="fixed panel col_span"):
        home_layouts.HomeRegion(
            id="r1", kind="note", resource_type="none", slot_role="fixed", col_span=10
        )
    with pytest.raises(ValidationError, match="fixed panel min_cols"):
        home_layouts.HomeRegion(
            id="r1", kind="note", resource_type="none", slot_role="fixed", min_cols=10
        )
    with pytest.raises(ValidationError, match="adaptive panel col_span"):
        home_layouts.HomeRegion(
            id="r1", kind="note", resource_type="none", slot_role="adaptive", col_span=4
        )
    with pytest.raises(ValidationError, match="adaptive panel min_cols"):
        home_layouts.HomeRegion(
            id="r1", kind="note", resource_type="none", slot_role="adaptive", min_cols=4
        )

    adaptive_a = home_layouts.HomeRegion(
        id="a1", kind="note", resource_type="none", slot_role="adaptive", adaptive_slot=0
    )
    adaptive_b = home_layouts.HomeRegion(
        id="a2", kind="note", resource_type="none", slot_role="adaptive", adaptive_slot=0
    )
    adaptive_c = home_layouts.HomeRegion(
        id="a3", kind="note", resource_type="none", slot_role="adaptive", adaptive_slot=1
    )
    with pytest.raises(ValidationError, match="duplicate adaptive_slot"):
        home_layouts.HomeLayout(regions=[adaptive_a, adaptive_b])
    with pytest.raises(ValidationError, match="at most 2 adaptive slots"):
        home_layouts.HomeLayout(
            regions=[
                adaptive_a,
                adaptive_c,
                home_layouts.HomeRegion(
                    id="a4", kind="note", resource_type="none", slot_role="adaptive"
                ),
            ]
        )

    # CompositionScope validation & durable_key variants
    with pytest.raises(ValidationError, match="valid worksurface view id"):
        home_layouts.CompositionScope(
            host="project", workspace_id="ws1", project_id="p1", view_id="bad view!"
        )
    with pytest.raises(ValidationError, match="personal owner_scope"):
        home_layouts.CompositionScope(
            host="project",
            workspace_id="ws1",
            project_id="p1",
            owner_scope="personal",
            owner_id="a:b",
        )
    with pytest.raises(ValidationError, match="baseline owner_scope"):
        home_layouts.CompositionScope(
            host="project",
            workspace_id="ws1",
            project_id="p1",
            owner_scope="baseline",
            owner_id="u1",
        )
    with pytest.raises(ValidationError, match="owner_id must be"):
        home_layouts.CompositionScope(
            host="project", workspace_id="ws1", project_id="p1", owner_id="bad:id"
        )
    with pytest.raises(ValidationError, match="home host does not take view_id"):
        home_layouts.CompositionScope(host="home", workspace_id="ws1", view_id="wv-1")

    unowned_view_scope = home_layouts.CompositionScope(
        host="project", workspace_id="ws1", project_id="p1", view_id="wv-1"
    )
    assert unowned_view_scope.durable_key() == "project:ws1:p1:v:wv-1"

    # _pick_adaptive_slot error branches
    locked_0 = adaptive_a.model_copy(update={"pinned": True})
    locked_1 = adaptive_c.model_copy(update={"pinned": True})
    with pytest.raises(home_layouts.LayoutError, match="outside 0"):
        home_layouts._pick_adaptive_slot([], 5)
    with pytest.raises(home_layouts.PinnedRegionWriteError, match="locked"):
        home_layouts._pick_adaptive_slot([locked_0], 0)
    with pytest.raises(home_layouts.LayoutError, match="already occupied"):
        home_layouts._pick_adaptive_slot([adaptive_a], 0)
    with pytest.raises(
        home_layouts.PinnedRegionWriteError, match="all 2 adaptive slots are locked"
    ):
        home_layouts._pick_adaptive_slot([locked_0, locked_1], None)
    with pytest.raises(home_layouts.LayoutError, match="all 2 adaptive slots are occupied"):
        home_layouts._pick_adaptive_slot([adaptive_a, adaptive_c], None)


def test_worksurface_views_model_validation_and_baseline_diff_changes() -> None:
    """Cover WorksurfaceViewMeta/ProjectViewsRecord validation, corrupt index, and baseline diff."""
    with pytest.raises(ValidationError, match="valid worksurface view id"):
        worksurface_views.WorksurfaceViewMeta(
            view_id="bad id", workspace_id="ws1", project_id="p1", title="Ok"
        )
    with pytest.raises(ValidationError, match="must not be empty"):
        worksurface_views.WorksurfaceViewMeta(
            view_id="wv-1", workspace_id="ws1", project_id="p1", title="   "
        )
    with pytest.raises(ValidationError, match="at most"):
        worksurface_views.WorksurfaceViewMeta(
            view_id="wv-1", workspace_id="ws1", project_id="p1", title="x" * 100
        )

    many = [
        worksurface_views.WorksurfaceViewMeta(
            view_id=f"wv-{i}", workspace_id="ws1", project_id="p1", title=f"V{i}", order=i
        )
        for i in range(worksurface_views.MAX_VIEWS_PER_PROJECT + 1)
    ]
    with pytest.raises(ValidationError, match="at most"):
        worksurface_views.ProjectViewsRecord(views=many)
    with pytest.raises(ValidationError, match="duplicate view_id"):
        worksurface_views.ProjectViewsRecord(views=[many[0], many[0]])
    with pytest.raises(home_layouts.LayoutError, match="non-empty id"):
        worksurface_views._validate_id("owner_id", "bad:id")

    # Unreadable stored index falls back cleanly to empty ProjectViewsRecord
    home_layouts.layout_store["project:ws1:p1:u:u1:views"] = {"views": "corrupt"}
    loaded = worksurface_views._load_index("project:ws1:p1:u:u1:views")
    assert loaded.views == []

    # Baseline diff reports changed title/order/hidden/regions and removed baseline views
    ws, proj, owner = "ws-diff", "proj-diff", "owner-diff"
    worksurface_views.list_views(ws, proj, owner_id=owner)
    second_meta, _ = worksurface_views.create_view(ws, proj, owner_id=owner, title="Second")
    second_id = second_meta.view_id
    third_meta, _ = worksurface_views.create_view(ws, proj, owner_id=owner, title="Third")
    third_id = third_meta.view_id

    worksurface_views.publish_baseline(ws, proj, owner_id=owner)

    # Mutate personal views relative to published baseline:
    # - rename, hide, reorder, add region to second_id
    # - delete third_id
    worksurface_views.rename_view(ws, proj, second_id, owner_id=owner, title="Second Renamed")
    worksurface_views.set_view_hidden(ws, proj, second_id, owner_id=owner, hidden=True)
    worksurface_views.reorder_view(ws, proj, second_id, owner_id=owner, order=0)
    scope = worksurface_views.view_layout_scope_for_write(ws, proj, second_id, owner_id=owner)
    home_layouts.add_region(scope, module="note", config={"text": "delta"})
    worksurface_views.delete_view(ws, proj, third_id, owner_id=owner)

    diff = worksurface_views.baseline_diff(ws, proj, owner_id=owner)
    assert diff["hasChanges"] is True
    assert any(r["view_id"] == third_id for r in diff["removedViews"])
    second_changes = next(c for c in diff["changedViews"] if c["view_id"] == second_id)
    joined = " | ".join(second_changes["changes"])
    assert "title:" in joined
    assert "order:" in joined
    assert "hidden:" in joined
    assert "regions:" in joined

    # Error and idempotency-replay branches on view mutations
    with pytest.raises(home_layouts.LayoutError, match="view title"):
        worksurface_views.rename_view(ws, proj, second_id, owner_id=owner, title="   ")
    with pytest.raises(worksurface_views.ViewNotFoundError):
        worksurface_views.rename_view(ws, proj, "wv-nope", owner_id=owner, title="Valid")
    _, r1 = worksurface_views.rename_view(
        ws, proj, second_id, owner_id=owner, title="Idem Name", idempotency_key="k-ren"
    )
    _, r2 = worksurface_views.rename_view(
        ws, proj, second_id, owner_id=owner, title="Idem Name", idempotency_key="k-ren"
    )
    assert r1.revision == r2.revision

    with pytest.raises(worksurface_views.ViewNotFoundError):
        worksurface_views.duplicate_view(ws, proj, "wv-nope", owner_id=owner)
    _, d1 = worksurface_views.duplicate_view(
        ws, proj, second_id, owner_id=owner, idempotency_key="k-dup"
    )
    _, d2 = worksurface_views.duplicate_view(
        ws, proj, second_id, owner_id=owner, idempotency_key="k-dup"
    )
    assert d1.revision == d2.revision

    with pytest.raises(worksurface_views.ViewNotFoundError):
        worksurface_views.reorder_view(ws, proj, "wv-nope", owner_id=owner, order=0)
    with pytest.raises(home_layouts.LayoutError, match="outside 0"):
        worksurface_views.reorder_view(ws, proj, second_id, owner_id=owner, order=99)
    ro1 = worksurface_views.reorder_view(
        ws, proj, second_id, owner_id=owner, order=0, idempotency_key="k-reord"
    )
    ro2 = worksurface_views.reorder_view(
        ws, proj, second_id, owner_id=owner, order=0, idempotency_key="k-reord"
    )
    assert ro1.revision == ro2.revision

    with pytest.raises(worksurface_views.ViewNotFoundError):
        worksurface_views.set_view_hidden(ws, proj, "wv-nope", owner_id=owner, hidden=True)
    h1 = worksurface_views.set_view_hidden(
        ws, proj, second_id, owner_id=owner, hidden=True, idempotency_key="k-hide"
    )
    h2 = worksurface_views.set_view_hidden(
        ws, proj, second_id, owner_id=owner, hidden=True, idempotency_key="k-hide"
    )
    assert h1.revision == h2.revision

    with pytest.raises(worksurface_views.ViewNotFoundError):
        worksurface_views.delete_view(ws, proj, "wv-nope", owner_id=owner)
    # Delete the duplicate and overview so the remaining hidden view auto-unhides
    dup_id = d1.views[-1].view_id
    del1 = worksurface_views.delete_view(ws, proj, dup_id, owner_id=owner, idempotency_key="k-del")
    del2 = worksurface_views.delete_view(ws, proj, dup_id, owner_id=owner, idempotency_key="k-del")
    assert del1.revision == del2.revision
    overview_id = next(v.view_id for v in del1.views if v.view_id != second_id)
    after_unhide = worksurface_views.delete_view(ws, proj, overview_id, owner_id=owner)
    assert len(after_unhide.views) == 1
    assert after_unhide.views[0].hidden is False
