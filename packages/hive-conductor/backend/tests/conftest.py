import asyncio
import os
import sys
from pathlib import Path
from typing import cast

import pytest

# This suite drives the app over plain HTTP through Starlette's TestClient, so
# it is a local-development context in the exact sense #369 defines one: a
# `Secure` cookie is never sent back over `http://`, and every route test that
# needs a logged-in session would fail with no session rather than with a
# meaningful error.
os.environ.setdefault("SESSION_COOKIE_SECURE", "false")
os.environ.setdefault("ALLOW_INSECURE_TRANSPORT", "true")

# The backend dir must come FIRST: the monorepo root also has a `services/`
# package (sandbox_broker) that shadows ours when the root pytest.ini's
# `pythonpath = .` wins the sys.path race.
_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) in sys.path:
    sys.path.remove(str(_BACKEND))
sys.path.insert(0, str(_BACKEND))


@pytest.fixture(autouse=True, scope="session")
def _init_engine() -> None:
    import services.engine as engine_mod
    from adapters.maistro_core import StubAgentPort

    if engine_mod._singleton is None:
        svc = engine_mod.EngineService()
        svc._agent_port = StubAgentPort()
        engine_mod._singleton = svc

    import services.foundation as foundation_mod

    if foundation_mod._singleton is None:
        f = foundation_mod.Foundation()
        foundation_mod._singleton = f

    import stores

    stores.initialize_stores()

    _seed_test_user()

    import tempfile

    from services import user_credentials as cred_svc

    cred_svc.init_credential_store(tempfile.mkdtemp(prefix="hive-cred-test-"))

    try:
        from services.design_render import init_design_render_service

        init_design_render_service()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _isolate_credential_store(tmp_path: Path):
    """Give each backend test a fresh encrypted store.

    The application store is a module-level dependency, so a credential saved
    by one route test must not alter another user's assertions in a later test.
    """
    from services import user_credentials as cred_svc

    previous = cred_svc._store
    cred_svc.init_credential_store(tmp_path / "credentials")
    yield
    cred_svc._store = previous


@pytest.fixture(autouse=True)
def _isolate_session_principal_cache_ttl():
    """Put the process-wide session cache's TTL back after each test.

    Starting the foundation against a fanout that cannot start turns the cache
    off for the life of the process, which is right in production and a leak
    in a test run: one startup test would otherwise leave every later test that
    relies on the cache with a TTL of zero.
    """
    from services.session_principal_cache import get_session_principal_cache

    cache = get_session_principal_cache()
    saved = cache._ttl
    yield
    cache._ttl = saved


@pytest.fixture(autouse=True)
def _isolate_persona_authoring_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Redirect wizard-authored persona templates to tmp_path."""
    import services.persona_authoring as persona_authoring

    monkeypatch.setattr(
        persona_authoring, "user_templates_dir", lambda: tmp_path / "persona_templates"
    )


@pytest.fixture(autouse=True)
def _isolate_schedule_projection_ledger():
    """Give each test a fresh schedule-projection ledger (#2467).

    The migration marker, tombstones, and pending-create markers are
    process-global product state (``services.schedule_projection``'s
    ``schedule_migration`` store), so a test that completes the legacy import
    would otherwise flip every later test's startup reconciliation into repair
    mode and silently change what its direct ``backfill`` calls mean. Snapshot
    and restore in place, the same way the username-claim index is isolated.
    """
    import copy

    from services import schedule_projection

    ledger_store = schedule_projection.schedule_migration
    snapshot = copy.deepcopy(dict(ledger_store.items()))
    schedule_projection.reset_projection_health()
    yield
    ledger_store.clear()
    for key, value in snapshot.items():
        ledger_store[key] = value
    schedule_projection.reset_projection_health()


@pytest.fixture(autouse=True)
def _isolate_username_claims():
    """Give each test its own username-claim index.

    Account allocation (#1061) routes every user creation through the
    process-global claim store, so an active claim left by one test makes a
    later test's fresh-users setup observe the name as already taken. Snapshot
    and restore the ORIGINAL store object in place: a test may have rebound
    the module attribute to its own store, and this fixture must restore the
    global regardless of what the attribute points at by teardown time.
    """
    import copy

    import stores

    claims_store = stores.username_claims
    snapshot = copy.deepcopy(dict(claims_store.items()))
    yield
    for key in list(claims_store.keys()):
        claims_store.pop(key)
    for key, value in snapshot.items():
        claims_store[key] = value


@pytest.fixture(autouse=True)
def _isolate_dashboard_layouts():
    """Give each test its own layout store."""
    import copy

    import stores

    snapshot = copy.deepcopy(dict(stores.dashboard_layouts.items()))
    yield
    for key in list(stores.dashboard_layouts.keys()):
        stores.dashboard_layouts.pop(key)
    for key, value in snapshot.items():
        stores.dashboard_layouts[key] = value


@pytest.fixture(autouse=True)
def _no_inherited_database(monkeypatch: pytest.MonkeyPatch):
    """The session engine is a stub, i.e. Hive with no database.

    A CI job that exports DATABASE_URL/DB_* for other suites would otherwise
    make the Workspace authority refuse its no-database fallback (#37).
    Tests that want a database set one themselves.
    """
    for name in ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _isolate_workspace_authority():
    """Do not let the canonical fallback/presentation adapter leak across tests."""
    from services import default_workspace
    from services.workspace_authority import reset_for_tests

    reset_for_tests()
    # The claim ledger is process-local state bound to the authority's
    # composition: `reset_for_tests` clears the presentation records a
    # resolved default needs, so a claim that outlives them is exactly the
    # "exists but its presentation is not loaded here" refusal — reset the
    # claims with the same adapter state they belong to.
    default_workspace.reset_for_tests()
    yield
    reset_for_tests()
    default_workspace.reset_for_tests()


@pytest.fixture(autouse=True)
def _no_runtime_materialization_source():
    """Each test starts with no runtime registered for definition
    materialization (#840 Slice 4). The bridge's own start() registers the
    runtime it built; tests that exercise runtime materialization register a
    container-shaped fake explicitly. Resetting around every test keeps a
    bridge-booted (or test-registered) runtime from leaking into a test that
    expects the honest stub behavior -- stamped non-dispatchable, no Agent."""
    import services.agent_materialization as materialization

    materialization.reset_runtime_source()
    yield
    materialization.reset_runtime_source()


def _set_canonical_workspace_members(workspace_id: str, roles: dict[str, str]) -> None:
    """Apply a legacy route-test member map through canonical Workspace authority."""
    from models.workspace import WorkspaceRole
    from services import workspace_authority

    target = dict(roles)
    if "owner" not in target.values():
        # The canonical invariant forbids an ownerless Workspace. Tests whose
        # point is only "the requester is not owner" get a neutral second owner
        # so they exercise that refusal without invalid data.
        target["__canonical_test_owner__"] = "owner"

    async def _apply() -> None:
        store = workspace_authority.canonical_store_for_tests()
        current = {
            membership.user_id: membership
            for membership in await store.list_memberships(workspace_id)
        }
        for user_id, role in target.items():
            if role == "owner":
                await workspace_authority.set_member(
                    workspace_id,
                    user_id=user_id,
                    role=cast(WorkspaceRole, role),
                )
        for user_id, role in target.items():
            if role != "owner":
                await workspace_authority.set_member(
                    workspace_id,
                    user_id=user_id,
                    role=cast(WorkspaceRole, role),
                )
        for user_id in current:
            if user_id not in target:
                await workspace_authority.remove_member(workspace_id, user_id=user_id)

    asyncio.run(_apply())


@pytest.fixture(autouse=True)
def _workspace_route_member_helper_uses_canonical_authority(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
):
    """Route tests that change roles must mutate the canonical membership seam.

    `test_workspaces.py` predates #37 and its `_set_members` helper wrote the
    legacy migration record directly. Keep those route scenarios intact while
    moving their setup onto the same canonical authority production now uses.
    """
    if Path(str(request.fspath)).name != "test_workspaces.py":
        yield
        return
    module = request.module
    if module is None or not hasattr(module, "_set_members"):
        yield
        return

    monkeypatch.setattr(module, "_set_members", _set_canonical_workspace_members)
    yield


@pytest.fixture(autouse=True)
def _legacy_registration_implementation_tests(request: pytest.FixtureRequest):
    """Let legacy implementation tests exercise /register under an open policy.

    Since #313 the shipped route enforces the durable registration policy —
    closed by default. For only the named legacy implementation modules, write
    an `open` policy record for the duration of the test.
    """
    legacy_modules = {
        "test_api.py",
        "test_auth_password_storage.py",
        "test_credential_security_audit.py",
        "test_credentials_api.py",
    }
    if Path(str(request.fspath)).name not in legacy_modules:
        yield
        return

    from services import registration_policy

    registration_policy.set_mode("open", actor="test:legacy-registration")
    try:
        yield
    finally:
        registration_policy.reset()


@pytest.fixture(scope="session")
def _chat_spine_container():
    from maistro.container import create_container
    from maistro.types import AgentConfig
    from maistro.types.config import SecurityConfig

    return asyncio.run(
        create_container(
            AgentConfig(
                router_api_key="test-key",
                database_url="memory://",
                security=SecurityConfig(
                    permission_preset="none",
                    permissions={"graph.node.execute": ["admin", "user"]},
                ),
            )
        )
    )


@pytest.fixture
def chat_run_spine(_chat_spine_container, monkeypatch: pytest.MonkeyPatch):
    """Give the engine a canonical Run spine, so model-reaching chat and voice
    turns are admitted as Runs rather than refused with a 503 (#1037).

    The Container's Workspace store is exposed alongside the spine (#37): the
    admission fence verifies that a Workspace exists canonically before it
    mints a Root, so the authorization authority and the Run spine must read
    the same canonical store — the one-store-per-process rule the shipped
    stack runs under (ADR-092326-97c4). The fixture used to withhold it, which
    let Workspace authority and the spine compose two disjoint in-memory
    stores: a default Workspace the authority created was invisible to the
    spine's fence, and admission 503'd. That split is the defect, not the
    fence.
    """
    from types import SimpleNamespace

    from services import chat_runs
    from services.engine import get_engine

    c = _chat_spine_container
    spine = SimpleNamespace(
        run_store=c.run_store,
        project_scope_store=c.project_scope_store,
        workspace_store=c.workspace_store,
        intent_registry=c.intent_registry,
        _close_chat_run=c._close_chat_run,
        _cancel_incomplete_admission=c._cancel_incomplete_admission,
        sentinel=getattr(c, "sentinel", None),
    )
    monkeypatch.setattr(get_engine(), "_agent_port", SimpleNamespace(container=spine))
    chat_runs.reset_for_tests()
    yield c
    chat_runs.reset_for_tests()


@pytest.fixture(autouse=True)
def _route_local_llm_alias_tracks_service_patch(monkeypatch: pytest.MonkeyPatch):
    """Keep older API tests' service-level LLM patches effective after #488."""
    import routes.chat as chat_routes
    import services.chat_completion as chat_service

    monkeypatch.setattr(chat_routes, "build_llm_port", lambda: chat_service.build_llm_port())


def _seed_test_user() -> None:
    import stores

    if len(stores.users) > 0:
        return

    from datetime import UTC, datetime

    now_ts = datetime.now(UTC)
    stores.users["user"] = stores.users._model_class(
        id="user",
        username="testuser",
        password_hash="$2b$12$hmpbR.C6bkLEJ4d9PYzoqOthlZNKk.WOSjXnLxHpC0Y3S6sgdYfPq",
        role="user",
        is_active=True,
        permissions=[],
        created_at=now_ts,
    )
    stores.users["admin"] = stores.users._model_class(
        id="admin",
        username="testadmin",
        password_hash="$2b$12$QByl/bXdX8r5UJOGZvS1uelzetMHaGLsRG0hu97dSDIerv2FFdbH.",
        role="admin",
        is_active=True,
        permissions=[],
        created_at=now_ts,
    )


@pytest.fixture(scope="session")
def authed_client():
    from fastapi.testclient import TestClient
    from main import app

    client = TestClient(app)
    r = client.post("/v1/auth/login", json={"username": "testuser", "password": "testpass"})
    assert r.status_code == 200
    return client


@pytest.fixture(scope="session")
def admin_client():
    from fastapi.testclient import TestClient
    from main import app

    client = TestClient(app)
    r = client.post("/v1/auth/login", json={"username": "testadmin", "password": "adminpass"})
    assert r.status_code == 200
    return client


@pytest.fixture
def rsi_activated(monkeypatch: pytest.MonkeyPatch):
    """A deployment with a valid RSI activation contract on file.

    The activation contract (#552 slice rsi-activation-contract) gates every
    entry path that starts RSI work or lands RSI output. Tests that exercise
    other properties of those paths monkeypatch the file read to a valid
    contract so the activation gate passes; the gate's own refusals are proven
    in test_rsi_activation_contract.py against the real loader.
    """
    from services import rsi_activation

    contract = (
        "{\n"
        '  "version": 1,\n'
        '  "backend": "container",\n'
        '  "topology": "conductor-dispatches-ephemeral-runner",\n'
        '  "cancellation": "bounded-docker-stop",\n'
        '  "restart": "run-state-not-durable",\n'
        '  "report_trust": "reports-untrusted-until-validated",\n'
        '  "activated_by": "test-operator",\n'
        '  "activated_at": "2026-01-01T00:00:00+00:00",\n'
        '  "expires_at": "2099-01-01T00:00:00+00:00"\n'
        "}"
    )
    monkeypatch.setattr(rsi_activation, "_read_contract_file", lambda: contract)


@pytest.fixture(autouse=True)
def _isolate_vault_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Redirect first-run vault provisioning to tmp_path."""
    import routes.setup as setup_routes

    monkeypatch.setattr(
        setup_routes,
        "_vault_paths",
        lambda: (str(tmp_path / "secrets.age"), str(tmp_path / "admin.key")),
    )


@pytest.fixture(autouse=True)
def _isolate_referral_ledger():
    """Give each test a fresh referral settlement ledger (#2723).

    The referral ledger is process-local authoritative state: settlements,
    reversals, and attributions. A test that settles a credit must not leave
    records that change another test's balance assertions.
    """
    from services import referral_ledger

    referral_ledger.configure_reward_resolver(None)
    referral_ledger.reset_ledger()
    yield
    referral_ledger.configure_reward_resolver(None)
    referral_ledger.reset_ledger()


@pytest.fixture
def canonical_graph_spine(monkeypatch: pytest.MonkeyPatch):
    """Explicit canonical in-memory owners for hermetic Graph execution tests.

    Test fixtures may use in-memory canonical stores. Product code must never
    silently create a separate document-shaped lifecycle when the bridge is absent.
    """
    from types import SimpleNamespace

    from services import workspace_authority
    from services.engine import get_engine

    from maistro.capabilities.effect_context import new_in_memory_effect_context
    from maistro.graph.durable_runs import CanonicalDurableRunStore, InMemoryGraphContinuationStore
    from maistro.providers.registry import InMemoryProviderRegistry
    from maistro.providers.router import CostAwareRouter
    from maistro.runs.store import InMemoryRunStore

    projects = workspace_authority.canonical_store_for_tests().project_store
    # Provision the Workspace through the canonical authority before minting
    # its Root (#37): the Project store verifies Workspace existence, so a
    # fixture that skips this step no longer gets free scope for an id
    # nothing owns.
    authority = workspace_authority.canonical_store_for_tests()
    if asyncio.run(authority.get("test-workspace")) is None:
        asyncio.run(
            authority.create(
                creator_user_id="test-user",
                name="test-workspace",
                workspace_id="test-workspace",
            )
        )
    project = asyncio.run(projects.create_root("test-workspace"))
    runs = InMemoryRunStore(project_store=projects)
    providers = InMemoryProviderRegistry()

    # Host user record for the acting principal (role intersection, #60/#845).
    import datetime as _dt

    import stores as _stores

    _stores.users["test-user"] = _stores.users._model_class(
        id="test-user",
        username="test-user",
        password_hash="unused",
        role="user",
        is_active=True,
        permissions=[],
        created_at=_dt.datetime.now(_dt.UTC),
    )

    # Sentinel with the shipped graph-node grant, so ordinary (reversible)
    # nodes run inline and world-reaching nodes sandbox -- the floors a shipped
    # deployment produces. Containers without a Sentinel stay fail-closed.
    from maistro.capabilities.bootstrap import default_capability_registry
    from maistro.security.permission_policy import build_permission_table
    from maistro.security.sentinel.delegation import InMemoryDelegationAuthority
    from maistro.security.sentinel.permission_source import CapabilityPermissionSource
    from maistro.security.sentinel.policy import Sentinel
    from maistro.security.warden.detector import Warden

    _table = build_permission_table(
        preset="none", permissions={"graph.node.execute": ["admin", "user"]}
    )
    sentinel = Sentinel(
        warden=Warden(),
        permission_table=_table,
        permission_source=CapabilityPermissionSource(
            base=_table, capabilities=default_capability_registry()
        ),
        tier_policy={},
        delegation_authority=InMemoryDelegationAuthority(),
    )

    container = SimpleNamespace(
        run_store=runs,
        graph_run_store=CanonicalDurableRunStore(runs, InMemoryGraphContinuationStore()),
        project_scope_store=projects,
        project_id=project.project_id,
        workspace_id=project.workspace_id,
        a2a_delegator=None,
        guest_peers=None,
        harness_adapters={},
        event_bus=None,
        capability_effects=new_in_memory_effect_context(),
        provider_registry=providers,
        llm_router=CostAwareRouter(providers),
        sentinel=sentinel,
        # Per-cycle discovery context (#1051): the default Container owns one;
        # the fixture models the contract with the bare no-op.
        discovery_context=None,
    )
    monkeypatch.setattr(get_engine(), "_agent_port", SimpleNamespace(container=container))
    yield container
    _stores.users.pop("test-user", None)


@pytest.fixture
def shipped_deployment_security():
    """The Sentinel authority the shipped Conductor profile states (#60, #845).

    Read from the shipped profile instead of restated here: the profile IS the
    deployment's authority statement, and a test that hard-codes the grant
    would keep proving an authority the product no longer ships. A profile
    that states no graph-node grant fails the DAG-execution proofs loudly (the
    node is blocked), which is the alarm the deployment contract wants.
    """
    import json

    import yaml

    from maistro.types.config import SecurityConfig

    profile_path = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    profile = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    environment = profile["services"]["hive-conductor"]["environment"]
    stated = dict(item.split("=", 1) for item in environment if "=" in item)
    return SecurityConfig(
        permission_preset=stated.get("MAISTRO_PERMISSION_PRESET", "none"),
        permissions=json.loads(stated.get("MAISTRO_PERMISSIONS", "{}")),
    )


@pytest.fixture
def host_user_actor():
    """Register the acting user as the host knows it, for one test.

    The node adapter's Sentinel gate resolves the principal's roles from the
    host's user store (``services.canonical_dag_runner._host_principal_roles``),
    so a DAG run needs an actor the host can resolve a role for -- exactly
    what an authenticated Conductor session provides in production. The record
    is removed again so the session-scoped store keeps the shape other tests
    see.
    """
    import stores

    registered: list[str] = []

    def _register(user_id: str, *, role: str = "user") -> str:
        from datetime import UTC, datetime

        stores.users[user_id] = stores.users._model_class(
            id=user_id,
            username=user_id,
            password_hash="unused",
            role=role,
            is_active=True,
            permissions=[],
            created_at=datetime.now(UTC),
        )
        registered.append(user_id)
        return user_id

    yield _register

    for user_id in registered:
        stores.users.pop(user_id, None)
