"""Adapters that implement AgentPort.

StubAgentPort  — explicit unavailable response when maistro-core is not configured.
MaistroCoreBridge — embeds maistro-core in-process; chat routes through Container.route_request().
The Agent roster receives the Container's canonical model client.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from config import parse_provider_gateway_keys

if TYPE_CHECKING:
    from config import Settings

#: The bundled compose stack's LiteLLM proxy: the documented default when a
#: deployment configures no gateway, not debug code.
_BUNDLED_GATEWAY_BASE = "http://localhost:4000/v1"  # DevSkim: ignore DS162092 until 2027-12-31


class StubAgentPort:
    """Explicit degraded-mode port used when maistro-core is unavailable.

    This object deliberately does not manufacture an assistant completion. A
    caller may keep the process alive for diagnostics/demo support, but chat
    cannot report success when the canonical Agent runtime failed to start.
    """

    async def route(
        self,
        messages: list[dict[str, Any]],
        *,
        auth: Any = None,
        session_id: str | None = None,
        intent_hint: str = "",
    ) -> dict[str, Any]:
        del messages, auth, session_id, intent_hint
        raise RuntimeError("maistro-core Agent runtime is unavailable")


class EmbeddedRuntime(NamedTuple):
    """What composing an embedded runtime built and must keep holding.

    ``agents`` is the roster the factory returned; ``llm`` is the client that
    roster runs on; ``preamble`` is the versioned PREAMBLE template the factory
    renders every soul behind (empty only where the manifest path never ran --
    see the read in ``_construct_runtime``). Runtime materialization (#840
    Slice 4) reuses all three so a definition materialized later stands behind
    exactly the construction and safety context the boot roster was seeded
    with. ``governed_egress`` is the one canonical model-chat authority this
    composition built over the Container (#718) -- the same authorities the
    roster's clients cross -- so callers that run conductor work outside the
    roster (the demo task backend) cross the same Invocation/quota boundary
    instead of a second, unrecorded HTTP path.
    """

    container: Any
    agents: dict[str, Any]
    llm: Any
    preamble: str
    governed_egress: Any
    admitted_calls: Any = None


async def _construct_runtime(settings: Settings) -> EmbeddedRuntime:
    """Compose what an embedded runtime needs: the wired Container, the
    canonical agent roster built over ``settings.maistro_agents_dir``, the LLM
    client that roster runs on, and the roster's PREAMBLE template.

    Shared by ``MaistroCoreBridge.start()`` and ``build_canonical_roster()``
    so a deployment materializing the roster without a bridge projects exactly
    the roster the bridge would have built -- one construction, one roster.
    Fail-closed by the factory's own contract: with ``require_agents=True`` a
    missing or empty roster raises rather than fabricating.
    """
    import os

    from services.governed_tools import HiveToolExposureRegistry
    from services.secrets import effective_llm_gateway_key
    from services.tool_executor import admitted_tool_executor

    from maistro.agents.factory import _load_preamble, create_agents
    from maistro.capabilities.admitted_model import AdmittedModelCalls
    from maistro.capabilities.model_chat import GovernedLLMClient, build_model_chat_client
    from maistro.capabilities.providers.llm_gateway import GatewayEndpoint
    from maistro.config.database import resolve_database_url
    from maistro.container import create_container
    from maistro.types.config import AgentConfig, SecurityConfig
    from maistro.types.errors import ConfigError

    llm_base = (settings.litellm_api_base or "").strip()
    # The one effective gateway credential per the documented precedence
    # matrix (#1824): vault -> MAISTRO_LLM_API_KEY -> LITELLM_API_KEY ->
    # supported proxy aliases -> None. Empty is fail-closed: every governed
    # door below (the Container's roster client, the admitted model calls and
    # this runtime's governed egress) then dispatches under no credential at
    # all -- there is no placeholder key to bear, and no adapter-local HTTP
    # path left that could synthesize one (#1084).
    llm_key = effective_llm_gateway_key(settings) or ""

    config = AgentConfig(
        router_api_key=settings.maistro_router_api_key or "",
        litellm_url=llm_base
        or "http://localhost:4000",  # DevSkim: ignore DS162092 until 2027-12-31
        litellm_key=llm_key,
        agents_dir=settings.maistro_agents_dir,
        # Stated, not inherited (#158). Core defaults this to "default" too,
        # so the value is the same today — but a Hive that changed its
        # default Workspace and a core that did not would then disagree
        # about where unscoped Runs live, silently.
        workspace_id=settings.hive_default_workspace_id,
        provider_config_path=settings.provider_config_path,
        # Per-pool gateway credentials (#2614): one credential per fleet pool,
        # registered under the reference id a family-provisioned Binding
        # names in `credential_refs`. The env arrives as a raw JSON string
        # (compose hands secret-shaped vars over optional-and-empty, #367);
        # parse here so an unconfigured boot stays {} -- and a malformed
        # blob stops startup, never per call. Empty stays fail-closed: no
        # pool credential, no per-pool authority.
        provider_gateway_keys=parse_provider_gateway_keys(settings.maistro_provider_gateway_keys),
        # Without this the container took the ephemeral branch and built
        # in-memory stores, however the deployment was configured -- the
        # bridge constructs `AgentConfig` directly, so it never passed
        # through `config.loader`, which is the only other caller that
        # resolves this. Binding the container's outcome store as "durable"
        # while it was in-memory is what made the omission visible (#696).
        #
        # `resolve_database_url` rather than a new Hive setting: it is the
        # one answer to "which database" for every caller, and it already
        # reads both `DATABASE_URL` and the `DB_*` set the shipped compose
        # file passes.
        database_url=resolve_database_url(),
        # The Sentinel permission table is fail-closed (#1165): an empty table
        # denies every tool, so the grants this deployment states must reach
        # the config the Container is built from.
        security=SecurityConfig(
            permission_preset=settings.maistro_permission_preset,
            permissions=settings.maistro_permissions,
        ),
        # Same reasoning, for the canonical `model.chat` Binding authority
        # (#1079): `bootstrap_model_bindings()` authorizes nothing when
        # `AgentConfig.model_bindings` is empty, so a Conductor's
        # `MAISTRO_MODEL_BINDINGS` declarations must reach the config this
        # embedded Container is built from, or every governed model-egress
        # node refuses every Binding.
        model_bindings=settings.maistro_model_bindings,
        evaluator_binding=settings.maistro_evaluator_binding,
    )

    # Bounded proactive discovery (#1051): the host's per-cycle context
    # provider is a Container-owned authority like the rest, so resolver-built
    # discovery nodes read the same instance every other authority comes from.
    # Assigned after construction rather than passed through create_container:
    # the Container's default (the bare, contributes-nothing provider) already
    # exists, and this swap keeps every create_container caller's signature
    # unchanged.
    from services.discovery import discovery_context_provider

    container = await create_container(config)
    container.discovery_context = discovery_context_provider()

    # Agent calls and Hive chat share the Container-owned governed client;
    # there is no adapter-local HTTP authority. The fallback only supports
    # container-shaped test seams and still composes the same core boundary.
    # Direct attribute read required by the wiring-reads ratchet (#1084).
    llm_client = container.model_chat_client
    if llm_client is None:
        llm_client = build_model_chat_client(
            endpoint=GatewayEndpoint(base_url=config.litellm_url, api_key=config.litellm_key),
            workspace_id=config.workspace_id,
        )
    # The deployment's gateway base, resolved once for both the roster's
    # model clients and this runtime's governed egress (#718) so the two
    # doors cannot drift onto different credentials or bases.
    model_endpoint = GatewayEndpoint(
        base_url=config.litellm_url,
        api_key=config.litellm_key,
        base_url_is_api_base=True,
    )
    admitted_calls = AdmittedModelCalls(
        container.capability_effects,
        registry=container.provider_registry,
        router=container.llm_router,
        endpoint=model_endpoint,
        run_store=container.run_store,
        binding_ids=tuple(binding.binding_id for binding in config.model_bindings),
        adapters=getattr(container, "provider_adapter_catalog", None),
    )
    # Boot Agents and later materialization share one AdmittedModelCalls helper;
    # no fabricated agent-runtime Binding or ambient credential (#1084). The
    # factory wraps the roster client; RuntimeSource.llm keeps the admitted
    # authority for Workspace-narrowed materialization.
    admitted_llm = GovernedLLMClient(admitted_calls)
    prompt_manager = container.prompt_manager

    agents_dir = settings.maistro_agents_dir
    if not os.path.isabs(agents_dir):
        # Resolve relative to hive-conductor backend directory
        agents_dir = os.path.join(os.path.dirname(__file__), "..", agents_dir)

    agents = await create_agents(
        agents_dir=agents_dir,
        prompt_manager=prompt_manager,
        llm=llm_client,
        context_builder=container.context_builder,
        warden=container.warden,
        sentinel=container.sentinel,
        # #847: pre-Sentinel tool denials (strategy allowlist gate and the
        # Agent's own undeclared-tool boundary) audit through the same
        # canonical trail as Sentinel decisions.
        audit_log=container.audit_log,
        learning_store=container.learning_store,
        # M4-B slice 4: the Gauntlet-gated promotion door, wired by the
        # container only when a learning evaluator was supplied (a promoter
        # without a Gauntlet is never constructed). ``None`` leaves the
        # turn-path promotion calls inert — no shipped configuration promotes
        # a learning that lacks validation provenance. Direct attribute read
        # required by the wiring-reads ratchet (#1084); the container always
        # carries the field.
        learning_promoter=container.learning_promoter,
        # ADR-091's Layer 0-4 assembly. The container has always built this
        # and nothing read it back, so the episodic memories the Conductor
        # stores never reached a prompt (#622).
        context_assembly_policy=container.context_assembly_policy,
        learning_extractor=container.learning_extractor,
        outcome_store=container.outcome_store,
        session_store=container.session_store,
        quota_tracker=container.quota_tracker,
        tracer=None,
        admitted_calls=admitted_calls,
        # The tool seam, closed (#840 Slice 5): an explicit, REAL executor
        # instead of the implicit None the bridge used to pass. The factory
        # still wires it only into agents whose identity declares tools, so
        # today's all-empty shipped manifests change nothing -- but the first
        # manifest (or materialized definition) that declares a tool executes
        # against hive's real tool functions instead of silently refusing via
        # react's un-guarded branch. ADR-082526-3ca6: the runtime that owns
        # the agents owns their delegation dependencies.
        tool_executor=admitted_tool_executor(admitted_calls, container=container),
        # Tool declarations do not supply schemas. Project the same host-owned
        # contracts the Invocation adapter enforces into Agent/model exposure.
        tool_registry=HiveToolExposureRegistry(),
        # Project the same roster allow-lists into the Container-owned A2A
        # receipt service. Without this, construction was wired but every
        # in-process delegation still refused as "no capabilities" (#147).
        a2a_delegator=container.a2a_delegator,
        require_agents=True,
    )
    # The template for runtime materialization. Tolerant on purpose: with
    # require_agents=True the factory just fail-closed on this exact file,
    # so a miss here cannot happen on the manifest path -- and on a future
    # DB-first roster (sa_engine + PgAgentRegistry) create_agents returns
    # before ever touching the filesystem, where a hard read would spuriously
    # fail a fully valid runtime. Empty template = souls render without the
    # safety preamble, which only the fake-seamed tests ever see.
    try:
        preamble = _load_preamble(Path(agents_dir))
    except ConfigError:
        preamble = ""
    # The one governed model-chat boundary this runtime exposes beyond the
    # roster (#718): the same container authorities and the same deployment
    # gateway endpoint the agents' clients got, so conductor work started
    # outside the roster (demo task execution) records Invocation/quota
    # evidence through the one canonical path instead of a private HTTP call.
    from maistro.capabilities.model_chat import ModelChatEgress

    governed_egress = ModelChatEgress(
        container.capability_effects,
        registry=container.provider_registry,
        router=container.llm_router,
        endpoint=model_endpoint,
    )
    return EmbeddedRuntime(
        container=container,
        agents=agents,
        llm=admitted_llm,
        preamble=preamble,
        governed_egress=governed_egress,
        admitted_calls=admitted_calls,
    )


async def build_canonical_roster(settings: Settings) -> dict[str, Any]:
    """The canonical agent roster, built exactly the way the embedded bridge
    builds it (``create_container`` + ``create_agents`` over
    ``settings.maistro_agents_dir``, fail-closed on a missing or empty
    roster).

    Used by the boot materializer when no bridge container exists. The
    container is constructed for its wiring dependencies and deliberately not
    retained: without a bridge there is no runtime to bind it to, which is
    exactly why materialized rows are then stamped ``dispatchable=False``
    rather than wearing the shape of an executable roster.
    """
    runtime = await _construct_runtime(settings)
    return runtime.agents


class MaistroCoreBridge:
    """AgentPort implementation that embeds maistro-core directly (one process, one port)."""

    def __init__(self) -> None:
        self._container: Any = None
        self._governed_egress: Any = None
        self._admitted_calls: Any = None

    @property
    def container(self) -> Any:
        """The wired maistro-core Container (holds the CapabilityRegistry), or None."""
        return self._container

    @property
    def governed_egress(self) -> Any:
        """The runtime's canonical model-chat authority, or None before start.

        The engine's demo task backend runs conductor work outside the agent
        roster; this is the seam that keeps that work on the same Invocation
        and quota ledger the roster's clients record on (#718), rather than a
        second unrecorded HTTP path.
        """
        return self._governed_egress

    @property
    def admitted_calls(self) -> Any:
        """Configured model calls requiring persisted execution admission."""
        return self._admitted_calls

    async def start(self, settings: Settings) -> None:
        runtime = await _construct_runtime(settings)
        self._container = runtime.container
        self._governed_egress = runtime.governed_egress
        self._admitted_calls = runtime.admitted_calls
        # Mutate the dict the container wired; never rebind the attribute.
        # `create_container` initializes an empty `agents` dict and hands that
        # same object to `_wire_hierarchy`, whose `_AgentMapSource` resolves
        # through the captured dict -- the closures capture the object, not its
        # contents. Assigning a fresh dict here (the old code) would leave the
        # hierarchy reading the original empty map forever: every hierarchical
        # resolution would raise `HierarchyError("unknown local agent ...")`
        # while `container.agents` itself looked perfectly populated.
        runtime.container.agents.clear()
        runtime.container.agents.update(runtime.agents)
        # Hand the runtime to the materialization service: definitions created
        # after boot (Forge, chat tools) materialize into THIS container's map
        # behind the same construction and PREAMBLE the boot roster got.
        from services.agent_materialization import register_runtime_source

        register_runtime_source(
            container=runtime.container,
            llm=runtime.llm,
            preamble=runtime.preamble,
        )

    async def route(
        self,
        messages: list[dict[str, Any]],
        *,
        auth: Any = None,
        session_id: str | None = None,
        intent_hint: str = "",
    ) -> dict[str, Any]:
        """Route one turn through the Container, as the caller's identity.

        `auth` is the `maistro.security.AuthContext` of the principal behind
        the turn. Without one the Container evaluates the turn as the
        role-less anonymous principal, whose every tool call the fail-closed
        permission table denies (#1165) -- so a caller that wants its agents
        to hold tool authority passes the principal it authenticated.
        """
        if self._container is None:
            raise RuntimeError("MaistroCoreBridge.start() was not called")
        return await self._container.route_request(
            messages,
            auth=auth,
            session_id=session_id,
            intent_hint=intent_hint,
        )
