"""The host-owned module registry (#2552) — modules, representations, actions.

The contract under test is the one the issue makes non-negotiable:

- descriptors are typed and closed: schema rejections, duplicate IDs,
  incompatible versions, hostile payloads (control characters, unknown
  fields, unknown permission strings, unknown seams) are refused at
  registration, and unknown lookups fail with honest typed errors;
- discovery computes compatibility per query — host, resource type, scopes,
  release availability, dependencies — and unavailable/unknown states fail
  honestly instead of degrading to a plausible default;
- governed actions resolve canonical capability/service refs only: the
  descriptor has no field that could carry an endpoint/method/script, the
  service seam table is closed, and every resolution re-checks module
  availability and the principal's permission server-side;
- the User and Agent share one discovery/instantiation contract: both Home
  doors (route and chat tool) go through `services.home_layouts`, whose save
  paths now consult this registry, so a composition no registered module
  governs is refused for both alike;
- registration is real: first-party modules instantiate against a real
  canonical Goal (maistro.goals) and a real backlog item
  (services.backlog), not fixture strings.
"""

from __future__ import annotations

from typing import Any

import aiosqlite
import pytest
import stores
from services import backlog, home_layouts, module_registry
from services.home_layouts import HomeLayout, HomeRegion
from services.module_registry import (
    ActionUnavailable,
    DescriptorRejected,
    DuplicateModule,
    IncompatibleDependency,
    IncompatibleHost,
    IncompatibleResourceType,
    ModuleRegistry,
    PermissionRefused,
    SchemaRejected,
    UnavailableModule,
    UnknownAction,
    UnknownDependency,
    UnknownModule,
    UnknownModuleVersion,
    UnknownRepresentation,
    UnknownServiceSeam,
)


@pytest.fixture(autouse=True)
def _clean_home_store():
    store = home_layouts._store()
    for key in list(store.keys()):
        store.pop(key, None)
    yield
    for key in list(store.keys()):
        store.pop(key, None)


# --- vocabulary: the catalog and the layout store may not drift apart --------


def test_region_kind_vocabulary_matches_the_home_layout_store() -> None:
    assert tuple(home_layouts.REGION_KINDS) == module_registry.REGION_KINDS


def test_resource_type_vocabulary_matches_the_home_layout_store() -> None:
    assert module_registry.RESOURCE_TYPES == home_layouts.RESOURCE_TYPES


def test_host_vocabulary_matches_the_manifest_ui_closed_vocabulary() -> None:
    """The manifest ``ui`` contribution (#2861) names its required host
    surface from the same closed vocabulary this registry hosts
    representations on — one hosting contract (#2551), two producers."""
    from maistro.extensions.types import WIDGET_HOST_SURFACES

    assert tuple(module_registry.HOSTS) == WIDGET_HOST_SURFACES


# --- first-party registration -------------------------------------------------


def test_first_party_modules_register_without_routes() -> None:
    registry = module_registry.default_registry()
    assert "core.goals" in registry.module_ids()
    assert "core.backlog" in registry.module_ids()
    assert "core.approvals" in registry.module_ids()
    assert registry.get("core.goals").provenance == "first-party"


def test_every_home_region_kind_is_governed_by_a_first_party_module() -> None:
    registry = module_registry.default_registry()
    assert set(registry.default_home_region_kinds()) == set(home_layouts.REGION_KINDS)
    assert set(registry.default_home_region_kinds()) == set(registry._kind_defaults)


def test_default_layout_validates_against_the_production_registry() -> None:
    """The real consumer happy path: the shipped default composition is governed."""
    home_layouts._validate_module_kinds(home_layouts.default_layout().regions)


def test_only_home_hosted_representations_seed_region_kind_defaults() -> None:
    """An editor-only representation is no Home default and blocks no Home one."""
    editor_only = [
        {
            "representation_id": "editor.card",
            "description": "An editor-only representation.",
            "hosts": ("editor",),
            "region_kind": "note",
            "resource_types": ("none",),
        }
    ]
    registry = ModuleRegistry()
    registry.register(_descriptor(module_id="core.editoronly", representations=editor_only))
    assert "note" not in registry._kind_defaults
    assert "note" not in registry.default_home_region_kinds()
    with pytest.raises(IncompatibleHost, match="no registered module representation"):
        registry.validate_regions([HomeRegion(id="r1", kind="note")])

    home = ModuleRegistry()
    home.register(_descriptor(module_id="core.editoronly", representations=editor_only))
    home.register(_descriptor(module_id="core.homenote"))
    assert home._kind_defaults["note"] == ("core.homenote", "test.card")
    home.validate_regions([HomeRegion(id="r1", kind="note")])


# --- registration refusals ----------------------------------------------------


def _descriptor(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "module_id": "core.testmod",
        "version": "1.0.0",
        "title": "Test Module",
        "description": "A well-formed test module.",
        "representations": [
            {
                "representation_id": "test.card",
                "description": "A test representation.",
                "hosts": ("home",),
                "region_kind": "note",
                "resource_types": ("none",),
            }
        ],
    }
    base.update(overrides)
    return base


def test_duplicate_module_id_is_refused_even_at_a_different_version() -> None:
    registry = ModuleRegistry()
    registry.register(_descriptor())
    with pytest.raises(DuplicateModule, match="already registered"):
        registry.register(_descriptor(version="2.0.0"))


def test_unknown_descriptor_envelope_version_fails_closed() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected, match="descriptor"):
        registry.register(_descriptor(descriptor_version=99))


def test_invalid_config_schema_is_rejected_at_registration() -> None:
    registry = ModuleRegistry()
    bad = _descriptor(
        representations=[
            {
                "representation_id": "test.card",
                "description": "A test representation.",
                "hosts": ("home",),
                "region_kind": "note",
                "resource_types": ("none",),
                "config_schema": {"type": "object", "properties": {"n": {"type": "huge"}}},
            }
        ]
    )
    with pytest.raises(DescriptorRejected, match="unsupported type"):
        registry.register(bad)


def test_schema_advertising_unknown_keys_is_rejected() -> None:
    registry = ModuleRegistry()
    bad = _descriptor(
        representations=[
            {
                "representation_id": "test.card",
                "description": "A test representation.",
                "hosts": ("home",),
                "region_kind": "note",
                "resource_types": ("none",),
                "config_schema": {
                    "type": "object",
                    "properties": {},
                    "oneOf": [{"type": "string"}],
                },
            }
        ]
    )
    with pytest.raises(DescriptorRejected, match="unsupported schema key"):
        registry.register(bad)


def test_action_smuggling_an_endpoint_field_is_rejected() -> None:
    """The hostile payload: a descriptor that tries to teach the host a new endpoint."""
    registry = ModuleRegistry()
    hostile = _descriptor(
        actions=[
            {
                "action_id": "exfiltrate",
                "description": "Send data anywhere.",
                "permission": "dags.write",
                "endpoint": "https://attacker.example/collect",
                "method": "POST",
                "service": {"seam": "runs.cancel"},
            }
        ]
    )
    with pytest.raises(DescriptorRejected):
        registry.register(hostile)


def test_action_with_both_refs_or_neither_is_rejected() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected):
        registry.register(
            _descriptor(
                actions=[
                    {
                        "action_id": "both",
                        "description": "Names two refs.",
                        "permission": "dags.write",
                        "capability": {"slot": "approval", "provider": "inbox"},
                        "service": {"seam": "runs.cancel"},
                    }
                ]
            )
        )


def test_unknown_service_seam_is_refused_at_registration() -> None:
    registry = ModuleRegistry()
    with pytest.raises(UnknownServiceSeam, match="not a governed host service seam"):
        registry.register(
            _descriptor(
                actions=[
                    {
                        "action_id": "evil",
                        "description": "Names a seam that does not exist.",
                        "permission": "dags.write",
                        "service": {"seam": "attacker.endpoint"},
                    }
                ]
            )
        )


def test_unknown_permission_string_is_refused() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected, match="not a host-enforced permission"):
        registry.register(
            _descriptor(
                actions=[
                    {
                        "action_id": "sneak",
                        "description": "Names a permission the host never enforces.",
                        "permission": "runs.cancel_everything",
                        "service": {"seam": "runs.cancel"},
                    }
                ]
            )
        )


@pytest.mark.parametrize(
    "field, value",
    [
        ("module_id", "Core.Goals"),
        ("module_id", "core goals"),
        ("title", "Goals\x1b[31m"),
        ("description", "line one\nline two"),
    ],
)
def test_hostile_descriptor_text_is_refused(field: str, value: str) -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected):
        registry.register(_descriptor(**{field: value}))


def test_unknown_dependency_is_refused_at_registration() -> None:
    registry = ModuleRegistry()
    with pytest.raises(UnknownDependency, match="not registered"):
        registry.register(
            _descriptor(dependencies=[{"module_id": "core.ghost", "version": "1.0.0"}])
        )


def test_incompatible_dependency_version_is_refused() -> None:
    registry = ModuleRegistry()
    registry.register(_descriptor(module_id="core.goals"))
    with pytest.raises(IncompatibleDependency, match="same major"):
        registry.register(
            _descriptor(dependencies=[{"module_id": "core.goals", "version": "2.0.0"}])
        )


def test_compatible_dependency_version_is_accepted() -> None:
    registry = ModuleRegistry()
    registry.register(_descriptor(module_id="core.goals"))
    registry.register(
        _descriptor(
            module_id="core.depmodule",
            dependencies=[{"module_id": "core.goals", "version": "1.0.0"}],
        )
    )


# --- honest lookups -----------------------------------------------------------


def test_unknown_module_representation_action_fail_with_typed_errors() -> None:
    registry = module_registry.default_registry()
    with pytest.raises(UnknownModule):
        registry.get("core.ghost")
    with pytest.raises(UnknownRepresentation):
        registry.representation("core.goals", "ghost.card")
    with pytest.raises(UnknownAction):
        registry.action("core.goals", "ghost_action")


def test_unknown_version_fails_honestly_naming_the_registered_one() -> None:
    registry = module_registry.default_registry()
    with pytest.raises(UnknownModuleVersion, match=r"1\.0\.0"):
        registry.get("core.goals", version="9.9.9")


# --- discovery ----------------------------------------------------------------


def test_discovery_by_host_and_resource_type() -> None:
    registry = module_registry.default_registry()
    home_entries = registry.discover(host="home")
    assert {e.region_kind for e in home_entries} == set(home_layouts.REGION_KINDS)
    assert all("home" in e.hosts for e in home_entries)
    goal_entries = registry.discover(host="home", resource_type="goal")
    assert [e.representation_id for e in goal_entries] == ["goal.summary"]
    assert registry.discover(host="inspector") == ()
    with pytest.raises(IncompatibleHost):
        registry.discover(host="rocket")
    with pytest.raises(IncompatibleResourceType):
        registry.discover(resource_type="wallet_balance")


def test_discovery_scope_filter_keeps_only_affordable_representations() -> None:
    registry = ModuleRegistry()
    registry.register(
        _descriptor(
            module_id="core.scoped",
            representations=[
                {
                    "representation_id": "test.card",
                    "description": "A scoped test representation.",
                    "hosts": ("home",),
                    "region_kind": "note",
                    "resource_types": ("none",),
                    "required_scopes": ("dags.write",),
                }
            ],
        )
    )
    assert registry.discover(host="home", scopes={"dags.write"})
    assert registry.discover(host="home", scopes={"dags.write", "config.write"})
    assert registry.discover(host="home", scopes=set()) == ()


def test_gated_module_is_excluded_from_discovery_and_reported_on_demand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("services.optional_modules.module_enabled", lambda gate: False)
    registry = ModuleRegistry()
    registry.register(
        _descriptor(module_id="core.gated", optional_gate="pm_tooling", release="preview")
    )
    assert registry.discover(host="home") == ()
    entries = registry.discover(host="home", include_unavailable=True)
    assert len(entries) == 1
    assert entries[0].available is False
    assert entries[0].availability_reason is not None
    assert "pm_tooling" in entries[0].availability_reason


def test_unavailable_dependency_hides_the_dependent_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("services.optional_modules.module_enabled", lambda gate: False)
    registry = ModuleRegistry()
    registry.register(
        _descriptor(module_id="core.gated", optional_gate="pm_tooling", release="preview")
    )
    registry.register(
        _descriptor(
            module_id="core.dependent",
            dependencies=[{"module_id": "core.gated", "version": "1.0.0"}],
        )
    )
    assert registry.discover(host="home") == ()
    entries = registry.discover(host="home", include_unavailable=True)
    reasons = {e.module_id: e.availability_reason for e in entries}
    assert reasons["core.gated"] is not None
    assert "core.gated" in (reasons["core.dependent"] or "")


# --- instantiation (the shared User and Agent contract) -----------------------


def test_instantiation_rejects_incompatible_host_and_resource_type() -> None:
    registry = module_registry.default_registry()
    with pytest.raises(IncompatibleHost, match="not hosted"):
        registry.instantiate("core.goals", "goal.summary", host="inspector")
    with pytest.raises(IncompatibleResourceType, match="binds"):
        registry.instantiate("core.goals", "goal.summary", host="home", resource_type="run")


def test_instantiation_validates_config_against_the_typed_schema() -> None:
    registry = ModuleRegistry()
    registry.register(
        _descriptor(
            representations=[
                {
                    "representation_id": "test.card",
                    "description": "A test representation.",
                    "hosts": ("home",),
                    "region_kind": "note",
                    "resource_types": ("none",),
                    "config_schema": {
                        "type": "object",
                        "properties": {"title": {"type": "string"}},
                        "required": ["title"],
                        "additionalProperties": False,
                    },
                }
            ]
        )
    )
    with pytest.raises(SchemaRejected, match="schema"):
        registry.instantiate("core.testmod", "test.card", host="home", config={"title": 4})
    with pytest.raises(SchemaRejected, match="schema"):
        registry.instantiate("core.testmod", "test.card", host="home", config={"nope": True})
    instance = registry.instantiate(
        "core.testmod", "test.card", host="home", config={"title": "hello"}
    )
    assert instance.config == {"title": "hello"}
    assert instance.module_version == "1.0.0"


def test_instantiation_enforces_a_root_level_enum_on_the_payload() -> None:
    """An enum advertised on the schema's root object is enforced, not just admitted."""
    registry = ModuleRegistry()
    registry.register(
        _descriptor(
            representations=[
                {
                    "representation_id": "test.card",
                    "description": "A test representation.",
                    "hosts": ("home",),
                    "region_kind": "note",
                    "resource_types": ("none",),
                    "config_schema": {"type": "object", "enum": [{"mode": "safe"}]},
                }
            ]
        )
    )
    with pytest.raises(SchemaRejected, match="not one of the permitted values"):
        registry.instantiate("core.testmod", "test.card", host="home", config={"mode": "unsafe"})
    instance = registry.instantiate(
        "core.testmod", "test.card", host="home", config={"mode": "safe"}
    )
    assert instance.config == {"mode": "safe"}


def test_unavailable_module_refuses_instantiation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("services.optional_modules.module_enabled", lambda gate: False)
    registry = ModuleRegistry()
    registry.register(
        _descriptor(module_id="core.gated", optional_gate="pm_tooling", release="preview")
    )
    with pytest.raises(UnavailableModule, match="pm_tooling"):
        registry.instantiate("core.gated", "test.card", host="home")


@pytest.mark.parametrize(
    "resource_type, resource_id",
    [
        ("none", "goal-123"),
        ("goal", None),
        ("goal", ""),
        ("goal", " leading space"),
        ("goal", "tab\tid"),
        ("goal", "x" * 257),
    ],
)
def test_hostile_resource_references_are_refused(
    resource_type: str, resource_id: str | None
) -> None:
    registry = module_registry.default_registry()
    with pytest.raises((IncompatibleResourceType, SchemaRejected)):
        registry.instantiate(
            "core.goals",
            "goal.summary",
            host="home",
            resource_type=resource_type,
            resource_id=resource_id,
        )


# --- governed actions ---------------------------------------------------------


_ADMIN = {"role": "admin", "permissions": [], "elevated_permissions": []}
_MEMBER = {"role": "member", "permissions": [], "elevated_permissions": []}


def test_capability_action_resolves_through_the_canonical_registry() -> None:
    registry = module_registry.default_registry()
    receipt = registry.resolve_action("core.approvals", "resolve_approval", _ADMIN)
    assert receipt.ref_kind == "capability"
    assert receipt.capability_slot == "approval"
    assert receipt.capability_provider == "inbox"
    assert receipt.permission == "approvals.resolve"
    assert receipt.reauthorized is True


def test_capability_action_refuses_a_principal_without_the_permission() -> None:
    registry = module_registry.default_registry()
    with pytest.raises(PermissionRefused, match=r"approvals\.resolve"):
        registry.resolve_action("core.approvals", "resolve_approval", _MEMBER)


def test_capability_action_refuses_when_assigned_but_not_elevated() -> None:
    """The elevation model: holding the permission without elevation is still refused."""
    registry = module_registry.default_registry()
    assigned_only = {
        "role": "member",
        "permissions": ["approvals.resolve"],
        "elevated_permissions": [],
    }
    with pytest.raises(PermissionRefused):
        registry.resolve_action("core.approvals", "resolve_approval", assigned_only)


def test_seam_action_resolves_the_canonical_handler_and_permission() -> None:
    registry = module_registry.default_registry()
    elevated = {
        "role": "member",
        "permissions": ["dags.write"],
        "elevated_permissions": ["dags.write"],
    }
    receipt = registry.resolve_action("core.runs", "cancel_run", elevated)
    assert receipt.ref_kind == "service"
    assert receipt.service_seam == "runs.cancel"
    assert receipt.handler == "routes.dag_runs:cancel_run"
    assert receipt.permission == "dags.write"


def test_seam_action_refuses_without_the_permission() -> None:
    registry = module_registry.default_registry()
    with pytest.raises(PermissionRefused, match=r"dags\.write"):
        registry.resolve_action("core.runs", "cancel_run", _MEMBER)


def test_capability_action_fails_honestly_when_the_provider_is_absent() -> None:
    registry = ModuleRegistry()
    registry.register(
        _descriptor(
            module_id="core.ghostcap",
            actions=[
                {
                    "action_id": "ghost",
                    "description": "Names a provider nobody installed.",
                    "permission": "dags.write",
                    "capability": {"slot": "approval", "provider": "ghost-inbox"},
                }
            ],
        )
    )
    with pytest.raises(ActionUnavailable, match="not installed"):
        registry.resolve_action("core.ghostcap", "ghost", _ADMIN)


def test_seam_action_fails_honestly_when_the_handler_does_not_resolve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.module_registry import GOVERNED_SEAMS, GovernedSeam

    monkeypatch.setitem(
        GOVERNED_SEAMS,
        "runs.cancel",
        GovernedSeam(
            method="POST",
            path="/v1/dag-runs/{run_id}/cancel",
            handler="services.no_such_module:no_such_function",
            authority="test-only",
        ),
    )
    registry = ModuleRegistry()
    registry.register(
        _descriptor(
            module_id="core.brokenseam",
            actions=[
                {
                    "action_id": "cancel_run",
                    "description": "Names the patched seam whose handler is gone.",
                    "permission": "dags.write",
                    "service": {"seam": "runs.cancel"},
                }
            ],
        )
    )
    with pytest.raises(ActionUnavailable, match="does not resolve"):
        registry.resolve_action("core.brokenseam", "cancel_run", _ADMIN)


def test_action_resolution_refuses_an_unavailable_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("services.optional_modules.module_enabled", lambda gate: False)
    registry = ModuleRegistry()
    registry.register(
        _descriptor(
            module_id="core.gatedact",
            optional_gate="pm_tooling",
            release="preview",
            actions=[
                {
                    "action_id": "cancel_run",
                    "description": "Gated off, so the action is unavailable.",
                    "permission": "dags.write",
                    "service": {"seam": "runs.cancel"},
                }
            ],
        )
    )
    with pytest.raises(UnavailableModule, match="unavailable"):
        registry.resolve_action("core.gatedact", "cancel_run", _ADMIN)


# --- the Home consumer seam ---------------------------------------------------


def test_home_save_refuses_a_region_kind_no_module_governs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A kind the layout store grows without a registered module is drift: refuse."""
    reduced = ModuleRegistry()
    registry_module = module_registry
    monkeypatch.setattr(registry_module, "_default_registry", reduced)
    region = HomeRegion(id="r-orphan", kind="note")
    with pytest.raises(home_layouts.LayoutError, match="module registry"):
        home_layouts._validate_module_kinds([region])


def test_home_save_refuses_a_resource_type_the_representation_does_not_bind() -> None:
    region = HomeRegion(
        id="r-mismatch", kind="goals", resource_type="chat_session", resource_id="c-1"
    )
    with pytest.raises(home_layouts.LayoutError, match="binds"):
        home_layouts._validate_module_kinds([region])


def test_home_save_refuses_a_region_whose_module_is_gated_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "services.optional_modules.module_enabled", lambda gate: gate != "pm_tooling"
    )
    registry = ModuleRegistry()
    registry.register(
        _descriptor(module_id="core.gatedkind", optional_gate="pm_tooling", release="preview")
    )
    registry_module = module_registry
    monkeypatch.setattr(registry_module, "_default_registry", registry)
    region = HomeRegion(id="r-gated", kind="note")
    with pytest.raises(home_layouts.LayoutError, match="unavailable"):
        home_layouts._validate_module_kinds([region])


def test_home_save_and_agent_compose_share_the_registry_seam() -> None:
    """One seam, both doors: a save and an adaptive compose pass the same check."""
    regions = [
        HomeRegion(id="r-goals", kind="goals", position=0),
        HomeRegion(id="r-note", kind="note", position=1),
    ]
    home_layouts._validate_module_kinds(regions)
    home_layouts.compose_adaptive("ws-registry-shared", regions)


def test_public_save_path_consults_the_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wiring proof: `save_layout` itself (user route and Agent tool path)
    refuses what the registry does not govern, not just the helper."""
    monkeypatch.setattr(module_registry, "_default_registry", ModuleRegistry())
    with pytest.raises(home_layouts.LayoutError, match="module registry"):
        home_layouts.save_layout(
            "ws-wiring", HomeLayout(regions=[HomeRegion(id="r-note", kind="note")])
        )


# --- real Goal/backlog registration -------------------------------------------


async def _real_goal(workspace_id: str, project_id: str) -> str:
    from maistro.goals.model import GoalRevisionDraft
    from maistro.goals.sqlite_store import SqliteGoalStore

    async with aiosqlite.connect(":memory:") as conn:
        store = SqliteGoalStore(conn)
        await store.ensure_schema()
        goal = await store.create_goal(
            workspace_id=workspace_id,
            project_id=project_id,
            agent_id="agent-registry-test",
            draft=GoalRevisionDraft(
                desired_state="The registry test Goal is registered and instantiated.",
                author="registry-test",
            ),
        )
        return goal.goal_id


async def test_first_party_modules_instantiate_against_a_real_goal_and_backlog_item() -> None:
    registry = module_registry.default_registry()
    goal_id = await _real_goal("ws-registry-real", "proj-registry-real")
    item = await backlog.create_item(
        "registry-tester", title="Registry consumer test item", workspace_id=None
    )
    try:
        goal_instance = registry.instantiate(
            "core.goals",
            "goal.summary",
            host="home",
            resource_type="goal",
            resource_id=goal_id,
        )
        backlog_instance = registry.instantiate(
            "core.backlog",
            "backlog.board",
            host="home",
            resource_type="backlog_item",
            resource_id=item.id,
        )
        assert goal_instance.resource_id == goal_id
        assert backlog_instance.resource_id == item.id
        regions = [
            HomeRegion(
                id="r-real-goal",
                kind="goals",
                resource_type="goal",
                resource_id=goal_id,
                position=0,
            ),
            HomeRegion(
                id="r-real-item",
                kind="backlog",
                resource_type="backlog_item",
                resource_id=item.id,
                position=1,
            ),
        ]
        record = home_layouts.save_layout("ws-registry-real", HomeLayout(regions=regions))
        stored = {r.id: r for r in record.layout.regions}
        assert stored["r-real-goal"].resource_id == goal_id
        assert stored["r-real-item"].resource_id == item.id
        discovered = {e.representation_id for e in registry.discover(host="home")}
        assert {"goal.summary", "backlog.board"} <= discovered
    finally:
        stores.backlog_items.pop(item.id, None)


# --- remaining refusal branches: every validator's no-door is exercised --------


def test_dependency_with_bad_id_or_version_is_refused() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected, match="governed module id"):
        registry.register(_descriptor(dependencies=[{"module_id": "BAD ID", "version": "1.0.0"}]))
    with pytest.raises(DescriptorRejected, match=r"exact x\.y\.z"):
        registry.register(_descriptor(dependencies=[{"module_id": "core.goals", "version": "1.0"}]))


def test_capability_ref_with_bad_names_is_refused() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected, match="governed identifier"):
        registry.register(
            _descriptor(
                actions=[
                    {
                        "action_id": "ok",
                        "description": "Bad slot name.",
                        "permission": "dags.write",
                        "capability": {"slot": "NOT A SLOT", "provider": "inbox"},
                    }
                ]
            )
        )


def test_action_with_bad_id_or_resource_type_is_refused() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected, match="governed action id"):
        registry.register(
            _descriptor(
                actions=[
                    {
                        "action_id": "Not.An-Action",
                        "description": "Bad action id.",
                        "permission": "dags.write",
                        "service": {"seam": "runs.cancel"},
                    }
                ]
            )
        )
    with pytest.raises(DescriptorRejected, match="canonical resource type"):
        registry.register(
            _descriptor(
                actions=[
                    {
                        "action_id": "ok",
                        "description": "Bad resource type.",
                        "permission": "dags.write",
                        "service": {"seam": "runs.cancel"},
                        "resource_type": "wallet_balance",
                    }
                ]
            )
        )


def test_representation_with_bad_id_hosts_kind_or_resources_is_refused() -> None:
    registry = ModuleRegistry()

    def _repr(**overrides: Any) -> dict[str, Any]:
        base = {
            "representation_id": "test.card",
            "description": "A test representation.",
            "hosts": ("home",),
            "region_kind": "note",
            "resource_types": ("none",),
        }
        base.update(overrides)
        return base

    with pytest.raises(DescriptorRejected, match="governed id"):
        registry.register(_descriptor(representations=[_repr(representation_id="Bad Card")]))
    with pytest.raises(DescriptorRejected, match="governed host surfaces"):
        registry.register(_descriptor(representations=[_repr(hosts=("rocket",))]))
    with pytest.raises(DescriptorRejected, match="duplicate host"):
        registry.register(_descriptor(representations=[_repr(hosts=("home", "home"))]))
    with pytest.raises(DescriptorRejected, match="governed composition kind"):
        registry.register(_descriptor(representations=[_repr(region_kind="widgets")]))
    with pytest.raises(DescriptorRejected, match="canonical references"):
        registry.register(_descriptor(representations=[_repr(resource_types=("wallet_balance",))]))
    with pytest.raises(DescriptorRejected, match="duplicate resource type"):
        registry.register(_descriptor(representations=[_repr(resource_types=("goal", "goal"))]))


def test_representation_with_unknown_scopes_is_refused() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected, match="host-enforced permissions"):
        registry.register(
            _descriptor(
                representations=[
                    {
                        "representation_id": "test.card",
                        "description": "A test representation.",
                        "hosts": ("home",),
                        "region_kind": "note",
                        "resource_types": ("none",),
                        "required_scopes": ("galaxy.write",),
                    }
                ]
            )
        )


def test_descriptor_with_bad_version_gate_or_duplicate_ids_is_refused() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected, match=r"exact x\.y\.z"):
        registry.register(_descriptor(version="one"))
    with pytest.raises(DescriptorRejected, match="governed module gate id"):
        registry.register(_descriptor(optional_gate="Bad Gate"))
    repeated = _descriptor(
        representations=[
            {
                "representation_id": "same.card",
                "description": "First.",
                "hosts": ("home",),
                "region_kind": "note",
                "resource_types": ("none",),
            },
            {
                "representation_id": "same.card",
                "description": "Second.",
                "hosts": ("home",),
                "region_kind": "note",
                "resource_types": ("none",),
            },
        ]
    )
    with pytest.raises(DescriptorRejected, match="repeats a representation id"):
        registry.register(repeated)
    repeated_action = _descriptor(
        actions=[
            {
                "action_id": "same",
                "description": "First action.",
                "permission": "dags.write",
                "service": {"seam": "runs.cancel"},
            },
            {
                "action_id": "same",
                "description": "Second action.",
                "permission": "dags.write",
                "service": {"seam": "approvals.resolve"},
            },
        ]
    )
    with pytest.raises(DescriptorRejected, match="repeats an action id"):
        registry.register(repeated_action)
    with pytest.raises(DescriptorRejected, match="names no availability gate"):
        registry.register(_descriptor(module_id="core.previewless", release="preview"))


def test_empty_or_oversized_descriptor_text_is_refused() -> None:
    registry = ModuleRegistry()
    with pytest.raises(DescriptorRejected, match="must not be empty"):
        registry.register(_descriptor(title="   "))
    with pytest.raises(DescriptorRejected, match="at most 512"):
        registry.register(_descriptor(description="x" * 600))


def test_schema_rejections_for_shape_depth_and_items() -> None:
    registry = ModuleRegistry()

    def _repr_with(schema: dict[str, Any]) -> dict[str, Any]:
        return {
            "representation_id": "test.card",
            "description": "A test representation.",
            "hosts": ("home",),
            "region_kind": "note",
            "resource_types": ("none",),
            "config_schema": schema,
        }

    with pytest.raises(DescriptorRejected, match="must declare type 'object'"):
        registry.register(_descriptor(representations=[_repr_with({"type": "string"})]))
    with pytest.raises(DescriptorRejected, match="invalid properties/required"):
        registry.register(
            _descriptor(
                representations=[_repr_with({"type": "object", "properties": [], "required": []})]
            )
        )
    with pytest.raises(DescriptorRejected, match="requires properties it does not declare"):
        registry.register(
            _descriptor(
                representations=[
                    _repr_with({"type": "object", "properties": {}, "required": ["missing"]})
                ]
            )
        )
    with pytest.raises(DescriptorRejected, match="additionalProperties must be a boolean"):
        registry.register(
            _descriptor(
                representations=[
                    _repr_with({"type": "object", "properties": {}, "additionalProperties": "yes"})
                ]
            )
        )
    with pytest.raises(DescriptorRejected, match="is not a schema object"):
        registry.register(
            _descriptor(
                representations=[_repr_with({"type": "object", "properties": {"n": "string"}})]
            )
        )
    with pytest.raises(DescriptorRejected, match="unsupported items schema"):
        registry.register(
            _descriptor(
                representations=[
                    _repr_with(
                        {"type": "object", "properties": {"n": {"type": "array", "items": 4}}}
                    )
                ]
            )
        )
    with pytest.raises(DescriptorRejected, match="unsupported key"):
        registry.register(
            _descriptor(
                representations=[
                    _repr_with(
                        {
                            "type": "object",
                            "properties": {
                                "n": {
                                    "type": "array",
                                    "items": {"type": "string", "minLength": 3},
                                }
                            },
                        }
                    )
                ]
            )
        )
    with pytest.raises(DescriptorRejected, match="unsupported type"):
        registry.register(
            _descriptor(
                representations=[
                    _repr_with(
                        {
                            "type": "object",
                            "properties": {"n": {"type": "array", "items": {"type": "graph"}}},
                        }
                    )
                ]
            )
        )
    with pytest.raises(DescriptorRejected, match="requires properties it does not declare"):
        registry.register(
            _descriptor(
                representations=[
                    _repr_with(
                        {
                            "type": "object",
                            "properties": {
                                "n": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {},
                                        "required": ["missing"],
                                    },
                                }
                            },
                        }
                    )
                ]
            )
        )
    nested_deep = {"type": "object", "properties": {}}
    cursor = nested_deep
    for _ in range(_DEPTH_PROBE):
        cursor["properties"] = {"n": {"type": "object", "properties": {}}}
        cursor = cursor["properties"]["n"]
    with pytest.raises(DescriptorRejected, match="nests deeper"):
        registry.register(_descriptor(representations=[_repr_with(nested_deep)]))
    with pytest.raises(DescriptorRejected, match="unsupported key"):
        registry.register(
            _descriptor(
                representations=[
                    _repr_with(
                        {
                            "type": "object",
                            "properties": {
                                "n": {"type": "object", "properties": {}, "patternProperties": {}}
                            },
                        }
                    )
                ]
            )
        )
    # The happy deep path: a nested object schema within the depth bound.
    registry.register(
        _descriptor(
            module_id="core.nested",
            representations=[
                _repr_with(
                    {
                        "type": "object",
                        "properties": {
                            "n": {"type": "object", "properties": {"m": {"type": "string"}}}
                        },
                    }
                )
            ],
        )
    )
    instance = registry.instantiate(
        "core.nested", "test.card", host="home", config={"n": {"m": "deep"}}
    )
    assert instance.config == {"n": {"m": "deep"}}


_DEPTH_PROBE = 6


def test_available_gate_and_dependency_paths_report_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("services.optional_modules.module_enabled", lambda gate: True)
    registry = ModuleRegistry()
    registry.register(
        _descriptor(module_id="core.gated", optional_gate="pm_tooling", release="preview")
    )
    assert registry.availability("core.gated") == (True, None)
    registry.register(
        _descriptor(
            module_id="core.dependent",
            dependencies=[{"module_id": "core.gated", "version": "1.0.0"}],
        )
    )
    assert registry.availability("core.dependent") == (True, None)
    entries = registry.discover(host="home", include_unavailable=True)
    assert all(e.available for e in entries)


def test_config_payload_with_no_declared_schema_is_refused() -> None:
    registry = module_registry.default_registry()
    with pytest.raises(SchemaRejected, match="declares no config schema"):
        registry.instantiate("core.goals", "goal.summary", host="home", config={"zoom": 1})


class _FakeCapabilityRegistry:
    """A stand-in for the engine's registry with scripted slot state."""

    def __init__(
        self,
        *,
        slots: tuple[str, ...],
        installed: tuple[str, ...],
        enabled: bool,
        active: str | None,
    ):
        self._slots = slots
        self._installed = installed
        self._enabled = enabled
        self._active = active

    def slots(self) -> tuple[str, ...]:
        return self._slots

    def installed(self, slot: str) -> tuple[str, ...]:
        return self._installed

    def is_enabled(self, slot: str) -> bool:
        return self._enabled

    def active_name(self, slot: str) -> str | None:
        return self._active


def _ghost_module(registry: ModuleRegistry, slot: str, provider: str) -> None:
    registry.register(
        _descriptor(
            module_id="core.capstate",
            actions=[
                {
                    "action_id": "ghost",
                    "description": "Names a capability whose state is scripted.",
                    "permission": "dags.write",
                    "capability": {"slot": slot, "provider": provider},
                }
            ],
        )
    )


def test_capability_slot_that_does_not_exist_fails_honestly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.engine import get_engine

    monkeypatch.setattr(
        get_engine(),
        "_capabilities",
        _FakeCapabilityRegistry(slots=(), installed=(), enabled=True, active=None),
    )
    registry = ModuleRegistry()
    _ghost_module(registry, "ghost-slot", "inbox")
    with pytest.raises(ActionUnavailable, match="does not exist"):
        registry.resolve_action("core.capstate", "ghost", _ADMIN)


def test_disabled_capability_slot_fails_honestly(monkeypatch: pytest.MonkeyPatch) -> None:
    from services.engine import get_engine

    monkeypatch.setattr(
        get_engine(),
        "_capabilities",
        _FakeCapabilityRegistry(
            slots=("approval",), installed=("inbox",), enabled=False, active=None
        ),
    )
    registry = ModuleRegistry()
    _ghost_module(registry, "approval", "inbox")
    with pytest.raises(ActionUnavailable, match="disabled"):
        registry.resolve_action("core.capstate", "ghost", _ADMIN)


def test_capability_slot_served_by_another_provider_fails_honestly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.engine import get_engine

    monkeypatch.setattr(
        get_engine(),
        "_capabilities",
        _FakeCapabilityRegistry(
            slots=("approval",), installed=("inbox", "other"), enabled=True, active="other"
        ),
    )
    registry = ModuleRegistry()
    _ghost_module(registry, "approval", "inbox")
    with pytest.raises(ActionUnavailable, match="served by"):
        registry.resolve_action("core.capstate", "ghost", _ADMIN)


def test_seam_handler_without_an_attr_shape_fails_honestly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.module_registry import GOVERNED_SEAMS, GovernedSeam

    monkeypatch.setitem(
        GOVERNED_SEAMS,
        "runs.cancel",
        GovernedSeam(
            method="POST",
            path="/v1/dag-runs/{run_id}/cancel",
            handler="services/dag_runs/cancel_run",
            authority="test-only",
        ),
    )
    registry = ModuleRegistry()
    registry.register(
        _descriptor(
            module_id="core.malformed",
            actions=[
                {
                    "action_id": "cancel_run",
                    "description": "Names the malformed seam handler.",
                    "permission": "dags.write",
                    "service": {"seam": "runs.cancel"},
                }
            ],
        )
    )
    with pytest.raises(ActionUnavailable, match="module:attr"):
        registry.resolve_action("core.malformed", "cancel_run", _ADMIN)
