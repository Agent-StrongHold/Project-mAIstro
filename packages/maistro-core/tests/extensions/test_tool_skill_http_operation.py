"""One generic HTTP operation bound through governed extension execution
(M9 PI-3, issue #3129).

The fixture package under ``fixtures/http_reader/`` is data only — a manifest
plus an entrypoint-object document carrying the ``operation`` descriptor —
and every test installs it through the public
:func:`maistro.extensions.tool_skill.compile_http_operation` API with no host
edits. Every dispatch crosses the canonical ``Capability -> Provider ->
Binding -> Invocation`` seam, so the durable states asserted here are
Invocation-ledger states, not handler return values:

* the fixture installs and binds without host edits;
* a canonical Attempt and a direct core runner call produce identical mapping
  and policy on ledger rows (production chat integration is NOT exercised);
* denied inputs (undeclared/malformed arguments, unbound secret, policy
  denial) cause no transport;
* cancellation, throttling, an unknown outcome and response validation each
  produce the expected durable state (UNKNOWN / FAILED / UNKNOWN / UNKNOWN);
* a path value cannot escape the locally bound origin;
* a dispatch under a Binding that does not carry exactly the compiled
  operation's authority is refused before policy, ledger, or transport —
  the durable artifact cannot name one authority while the handler
  exercises another.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from maistro.capabilities.effect_context import new_in_memory_effect_context
from maistro.capabilities.invocation import InvocationStatus
from maistro.extensions.tool_skill import (
    OPERATION_CONFIG_KEY,
    BindingAuthorityError,
    EnvSecretSource,
    ExtensionToolCancellation,
    ExtensionToolCatalog,
    ExtensionToolOutcome,
    ExtensionToolRunner,
    OperationInputRejected,
    ToolAccessPolicy,
    ToolNotAllowlisted,
    compile_http_operation,
    effect_key_for,
)
from maistro.extensions.tool_skill.http_operation import (
    HttpOperationDescriptor,
    HttpOperationError,
    OperationParameter,
    OperationResponse,
    SharedClientTransport,
    _build_url,
)
from maistro.graph import Graph, Node
from maistro.policy.types import Decision, PolicyVerdict
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.concurrency import RunConcurrencyLimits
from maistro.runs.execution import AttemptExecutionService
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.store import InMemoryRunStore
from maistro.runtime import PythonExecutionRuntime
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

pytestmark = pytest.mark.contract("behavioral")

PACKAGE_DIR = Path(__file__).parent / "fixtures" / "http_reader"

WORKSPACE = "http-op-ws"
PROJECT = "http-op-project"
TOOL_ID = "acme.http-reader"
CAPABILITY = "extension.tool:acme.http-reader"


# ---------------------------------------------------------------------------
# Fixtures: the on-disk package, the recording transport, the secret source.
# ---------------------------------------------------------------------------


def manifest_document() -> dict[str, Any]:
    return json.loads((PACKAGE_DIR / "extension.json").read_text())


def entrypoint_document() -> dict[str, Any]:
    return json.loads((PACKAGE_DIR / "operation.json").read_text())


class RecordingTransport:
    """Scripted transport that records every request it is asked to send."""

    def __init__(self, script: list[Any] | None = None) -> None:
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self._script = list(script or [])

    async def request(self, method: str, url: str, *, headers: dict[str, str]) -> OperationResponse:
        self.requests.append((method, url, dict(headers)))
        if not self._script:
            return OperationResponse(
                status=200,
                headers={"content-type": "application/json"},
                content=b'{"ok": true}',
            )
        action = self._script.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


class MappingSecrets:
    """Secret source over an explicit mapping — the host's stand-in."""

    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)
        self.resolved: list[str] = []

    def resolve(self, reference: str) -> str | None:
        self.resolved.append(reference)
        return self._values.get(reference)


async def _allow(_binding: Any, _request: Any, _context: Any) -> PolicyVerdict:
    return PolicyVerdict(Decision.ALLOW, reason="reader allowed", rule="http-op.allow")


async def _deny(_binding: Any, _request: Any, _context: Any) -> PolicyVerdict:
    return PolicyVerdict(Decision.DENY, reason="reader denied", rule="http-op.deny")


def install(
    catalog: ExtensionToolCatalog,
    transport: RecordingTransport,
    secrets: MappingSecrets,
):
    """Compile the on-disk fixture into the catalog — the public install path."""
    from maistro.extensions.tool_skill import ExtensionContract

    contract = ExtensionContract.from_manifest(manifest_document(), digest="cafe01")
    return compile_http_operation(
        contract,
        entrypoint_document(),
        catalog=catalog,
        transport=transport,
        secret_source=secrets,
    )


def binding_for(compiled, catalog: ExtensionToolCatalog):
    return compiled.binding(workspace_id=WORKSPACE, project_id=PROJECT)


def invoke_arguments() -> dict[str, Any]:
    return {"item_id": "42", "limit": "5", "verbose": True}


# ---------------------------------------------------------------------------
# 1. Install the fixture HTTP reader without host edits.
# ---------------------------------------------------------------------------


async def test_fixture_http_reader_installs_without_host_edits() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))

    assert compiled.tool_id == TOOL_ID
    assert catalog.get(TOOL_ID) is compiled.tool
    assert compiled.tool.capability == CAPABILITY
    # The host classification is the manifest's derived floor, not the
    # package's read-only self-description: network.outbound raises it.
    assert compiled.tool.reversibility == "reversible"

    binding = binding_for(compiled, catalog)
    assert binding.capability == CAPABILITY
    operation = binding.config["http_operation"]
    # Resource origin and secret reference are bound locally into the
    # durable authorization artifact — never derivable from call input.
    assert operation["origin"] == "https://api.example.com:443"
    assert operation["method"] == "GET"
    assert operation["path"] == "/items/{item_id}"
    assert operation["secret_ref"] == "ACME_READER_TOKEN"
    assert operation["secret_header"] == "Authorization"
    assert binding.config["permissions"]["network_allow"] == ["api.example.com"]
    assert binding.config["permissions"]["secret_refs"] == ["ACME_READER_TOKEN"]
    # The model-facing exposure carries the manifest facts only.
    described = compiled.tool.describe()
    assert described["tool_id"] == TOOL_ID
    assert described["network_allow"] == ["api.example.com"]


async def test_install_refuses_descriptors_outside_the_approved_manifest() -> None:
    catalog = ExtensionToolCatalog()
    document = entrypoint_document()
    document["operation"]["origin"] = "https://evil.example.org"
    from maistro.extensions.tool_skill import ExtensionContract

    contract = ExtensionContract.from_manifest(manifest_document(), digest="cafe01")
    with pytest.raises(HttpOperationError, match=r"network\.allow"):
        compile_http_operation(
            contract,
            document,
            catalog=catalog,
            transport=RecordingTransport(),
            secret_source=MappingSecrets({}),
        )
    assert catalog.get(TOOL_ID) is None


# ---------------------------------------------------------------------------
# 2. Invoke from graph and chat; identical mapping, policy and correlation.
# ---------------------------------------------------------------------------


async def _spine() -> tuple[InMemoryRunStore, str, str]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(WORKSPACE)
    project = await projects.create(
        workspace_id=WORKSPACE, parent_project_id=root.project_id, name="HTTP ops"
    )
    store = InMemoryRunStore(project_store=projects, concurrency_limits=RunConcurrencyLimits())
    return store, WORKSPACE, project.project_id


async def _running_node_run(
    store: InMemoryRunStore,
    workspace_id: str,
    project_id: str,
    node_id: str,
) -> tuple[str, str]:
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="HTTP operation node",
        nodes=[Node(node_id=node_id, node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id=node_id)
    node_run = await store.transition_node_run(node_run.node_run_id, RunStatus.QUEUED)
    node_run = await store.transition_node_run(node_run.node_run_id, RunStatus.RUNNING)
    return run.run_id, node_run.node_run_id


async def test_invoked_from_graph_through_a_canonical_attempt() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "tok-1"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    store, workspace_id, project_id = await _spine()
    run_id, node_run_id = await _running_node_run(store, workspace_id, project_id, "node-1")
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def executor(_work: Any, attempt: Any) -> ExtensionToolOutcome:
        return await compiled.invoke(
            effects,
            binding,
            invoke_arguments(),
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt.attempt_id,
            actor_id="user-7",
        )

    def context_factory(attempt: Any, _execution_context: Any) -> Any:
        return attempt

    terminal = await service.execute(
        node_run_id,
        None,
        None,
        executor=executor,
        context_factory=context_factory,
    )

    assert terminal.status is AttemptStatus.COMPLETED
    outcome = terminal.result
    assert outcome.success
    assert outcome.result == {"status": 200, "body": {"ok": True}}
    # The transport saw exactly the declared request: method and origin are
    # the bound ones; the path substitution and query conversion are the
    # declared structured conversions of the model-supplied arguments.
    assert transport.requests == [
        (
            "GET",
            "https://api.example.com:443/items/42?limit=5&verbose=true",
            {"Accept": "application/json", "Authorization": "Bearer tok-1"},
        )
    ]
    # The durable row carries the graph correlation end to end.
    stored = await effects.invocation_store.get(outcome.invocation_id)
    assert stored is not None
    assert stored.run_id == run_id
    assert stored.node_run_id == node_run_id
    assert stored.attempt_id == terminal.attempt_id
    assert stored.workspace_id == WORKSPACE
    assert stored.binding.capability == CAPABILITY
    assert stored.binding.config["http_operation"]["origin"] == "https://api.example.com:443"


async def test_runner_produces_identical_mapping_and_policy() -> None:
    """Core runner parity only: this does not exercise production chat dispatch.

    The graph path runs inside a canonical Attempt; the runner call below
    supplies synthetic correlation and is not proof of chat integration.
    """
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "tok-1"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    store, workspace_id, project_id = await _spine()
    graph_run, graph_node = await _running_node_run(store, workspace_id, project_id, "node-1")
    chat_run, chat_node = await _running_node_run(store, workspace_id, project_id, "node-1")
    service = AttemptExecutionService(store=store, runtime=PythonExecutionRuntime())

    async def graph_executor(_work: Any, attempt: Any) -> ExtensionToolOutcome:
        return await compiled.invoke(
            effects,
            binding,
            invoke_arguments(),
            run_id=graph_run,
            node_run_id=graph_node,
            attempt_id=attempt.attempt_id,
        )

    graph_terminal = await service.execute(
        graph_node,
        None,
        None,
        executor=graph_executor,
        context_factory=lambda attempt, _ctx: attempt,
    )

    # Chat dispatch: the model-facing name-based entry, chat-attempt correlation.
    runner = ExtensionToolRunner(
        effects, catalog, access=ToolAccessPolicy(workspace_allowed=frozenset({TOOL_ID}))
    )
    chat_outcome = await runner.invoke(
        TOOL_ID,
        binding,
        invoke_arguments(),
        run_id=chat_run,
        node_run_id=chat_node,
        attempt_id="chat-attempt-1",
        actor_id="user-8",
    )

    assert graph_terminal.status is AttemptStatus.COMPLETED
    assert chat_outcome.success
    # Identical mapping: same effect key derivation, same single transport
    # request shape (the graph call and the chat call each did one).
    assert effect_key_for(TOOL_ID, invoke_arguments()) == chat_outcome.invocation.effect_key
    assert graph_terminal.result.result == chat_outcome.result
    assert len(transport.requests) == 2
    assert transport.requests[0] == transport.requests[1]
    # Identical policy: both rows ran under the same allow rule.
    graph_row = await effects.invocation_store.get(graph_terminal.result.invocation_id)
    chat_row = await effects.invocation_store.get(chat_outcome.invocation_id)
    assert graph_row is not None and chat_row is not None
    assert graph_row.binding.capability == chat_row.binding.capability == CAPABILITY
    assert graph_row.binding.config == chat_row.binding.config
    # Identical, but never shared: each row carries its own correlation.
    assert (graph_row.run_id, graph_row.node_run_id, graph_row.attempt_id) == (
        graph_run,
        graph_node,
        graph_terminal.attempt_id,
    )
    assert (chat_row.run_id, chat_row.node_run_id, chat_row.attempt_id) == (
        chat_run,
        chat_node,
        "chat-attempt-1",
    )
    policy_events = [
        event
        for event in await effects.event_store.list_stream(f"workspace:{WORKSPACE}")
        if event.type == "capability.invocation.policy_decision"
    ]
    rules = {event.payload["rule"] for event in policy_events}
    assert rules == {"http-op.allow"}
    attempts = {event.attempt_id for event in policy_events}
    assert {graph_terminal.attempt_id, "chat-attempt-1"} <= attempts


async def test_runner_refuses_a_tool_outside_the_allowlist() -> None:
    catalog = ExtensionToolCatalog()
    compiled = install(catalog, RecordingTransport(), MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)
    runner = ExtensionToolRunner(effects, catalog, access=ToolAccessPolicy())
    with pytest.raises(ToolNotAllowlisted):
        await runner.invoke(
            TOOL_ID,
            binding,
            {"item_id": "42"},
            run_id="r",
            node_run_id="n",
            attempt_id="a",
        )


# ---------------------------------------------------------------------------
# 3. Denied inputs cause no transport.
# ---------------------------------------------------------------------------


def _denied_input_cases() -> list[tuple[str, dict[str, Any], str]]:
    return [
        ("undeclared parameter", {"item_id": "42", "evil": "x"}, "not declared"),
        ("missing required parameter", {"limit": 5}, "is required"),
        ("malformed integer", {"item_id": "42", "limit": "five"}, "expected an integer"),
        ("malformed boolean", {"item_id": "42", "verbose": "maybe"}, "expected a boolean"),
    ]


async def test_denied_inputs_cause_no_transport_and_fail_durably() -> None:
    for why, arguments, match in _denied_input_cases():
        catalog = ExtensionToolCatalog()
        transport = RecordingTransport()
        compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
        effects = new_in_memory_effect_context(policy_evaluator=_allow)
        binding = binding_for(compiled, catalog)

        outcome = await compiled.invoke(
            effects,
            binding,
            arguments,
            run_id="run-1",
            node_run_id="node-1",
            attempt_id="attempt-1",
        )

        assert not transport.requests, why
        assert outcome.status is InvocationStatus.FAILED
        assert outcome.error.startswith("http_operation_input_rejected")
        assert match in outcome.error
        # Durable state: FAILED (provably no effect — nothing was sent).
        stored = await effects.invocation_store.get(outcome.invocation_id)
        assert stored is not None, why
        assert stored.status is InvocationStatus.FAILED


async def test_unbound_secret_refuses_before_transport() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    outcome = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42"},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )

    assert transport.requests == []
    assert outcome.status is InvocationStatus.FAILED
    assert outcome.error.startswith("http_operation_secret_unbound")
    stored = await effects.invocation_store.get(outcome.invocation_id)
    assert stored is not None and stored.status is InvocationStatus.FAILED


async def test_policy_denial_creates_no_invocation_and_no_transport() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_deny)
    binding = binding_for(compiled, catalog)

    outcome = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42"},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )

    assert transport.requests == []
    assert outcome.status is InvocationStatus.FAILED
    assert outcome.error_code == "policy_denied"
    assert outcome.invocation is None


async def test_path_values_cannot_escape_the_bound_origin() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    denied = await compiled.invoke(
        effects,
        binding,
        {"item_id": "../../admin", "limit": 1},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )

    # Dot segments are refused before any transport: a descriptor-driven
    # tool never renders a traversal sequence into its declared route.
    assert transport.requests == []
    assert denied.status is InvocationStatus.FAILED
    assert denied.error.startswith("http_operation_input_rejected")
    assert "'..'" in denied.error

    allowed = await compiled.invoke(
        effects,
        binding,
        {"item_id": "v1.2/file report", "limit": 1},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )

    # A value with ordinary dots and spaces is percent-encoded into the
    # declared template and stays on the bound origin.
    assert allowed.success
    assert len(transport.requests) == 1
    method, url, _headers = transport.requests[0]
    assert method == "GET"
    assert url.startswith("https://api.example.com:443/items/")
    assert "%2F" in url
    assert ".." not in url.split("items/")[-1].split("?")[0]


# ---------------------------------------------------------------------------
# 4. Cancellation, throttling, unknown outcome, response validation.
# ---------------------------------------------------------------------------


async def test_throttled_read_is_the_retryable_failed_state() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport(
        script=[OperationResponse(status=429, headers={}, content=b'{"busy": true}')]
    )
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    outcome = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42"},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )

    assert len(transport.requests) == 1
    assert outcome.status is InvocationStatus.FAILED
    assert outcome.error.startswith("http_operation_throttled")
    # Durable state: FAILED — a refused read is provably no-effect, so the
    # ledger admits a retry instead of raising UnsafeEffectRetry.
    stored = await effects.invocation_store.get(outcome.invocation_id)
    assert stored is not None and stored.status is InvocationStatus.FAILED


async def test_exchange_interrupted_mid_flight_is_durable_unknown() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport(script=[RuntimeError("read timeout after send")])
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    outcome = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42"},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )

    assert len(transport.requests) == 1
    assert outcome.status is InvocationStatus.FAILED
    assert outcome.error_code == "handler_error"
    # Durable state: UNKNOWN — the request was sent; the remote outcome is
    # not provably absent, so the ledger refuses to admit a repeat.
    stored = await effects.invocation_store.get(outcome.invocation_id)
    assert stored is not None and stored.status is InvocationStatus.UNKNOWN


async def test_response_validation_failure_is_durable_unknown() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport(
        script=[OperationResponse(status=200, headers={}, content=b"<html>not json</html>")]
    )
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    outcome = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42"},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )

    assert len(transport.requests) == 1
    assert outcome.status is InvocationStatus.FAILED
    assert outcome.error.startswith("http_operation_response_invalid")
    # Durable state: UNKNOWN — the exchange completed (the read landed); only
    # the payload broke the declared contract.
    stored = await effects.invocation_store.get(outcome.invocation_id)
    assert stored is not None and stored.status is InvocationStatus.UNKNOWN


async def test_unexpected_status_is_response_validation_failure() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport(
        script=[OperationResponse(status=404, headers={}, content=b'{"missing": true}')]
    )
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    outcome = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42"},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )

    assert outcome.error.startswith("http_operation_response_invalid")
    assert "status=404" in outcome.error
    stored = await effects.invocation_store.get(outcome.invocation_id)
    assert stored is not None and stored.status is InvocationStatus.UNKNOWN


async def test_deadline_expiry_is_the_canonical_cancellation_family() -> None:
    import asyncio

    class SlowTransport:
        def __init__(self) -> None:
            self.requests: list[str] = []

        async def request(self, method: str, url: str, *, headers: Any) -> OperationResponse:
            self.requests.append(url)
            await asyncio.sleep(10)
            raise AssertionError("the deadline should have cancelled this first")

    catalog = ExtensionToolCatalog()
    transport = SlowTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    with pytest.raises(ExtensionToolCancellation) as excinfo:
        await compiled.invoke(
            effects,
            binding,
            {"item_id": "42"},
            run_id="run-1",
            node_run_id="node-1",
            attempt_id="attempt-1",
            timeout_s=0.05,
        )

    outcome = getattr(excinfo.value, "outcome", None)
    assert outcome is not None
    assert outcome.status is InvocationStatus.UNKNOWN
    assert outcome.error_code == "deadline_exceeded"
    assert transport.requests == ["https://api.example.com:443/items/42?limit=10"]
    # Durable state: UNKNOWN — the ledger terminalized the interrupted call.
    stored = await effects.invocation_store.get(outcome.invocation_id)
    assert stored is not None and stored.status is InvocationStatus.UNKNOWN


async def test_external_cancellation_reaches_the_durable_ledger() -> None:
    import asyncio

    started = asyncio.Event()

    class HangingTransport:
        async def request(self, method: str, url: str, *, headers: Any) -> OperationResponse:
            started.set()
            await asyncio.sleep(10)
            raise AssertionError("cancelled before completion")

    catalog = ExtensionToolCatalog()
    compiled = install(catalog, HangingTransport(), MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    task = asyncio.create_task(
        compiled.invoke(
            effects,
            binding,
            {"item_id": "42"},
            run_id="run-1",
            node_run_id="node-1",
            attempt_id="attempt-1",
        )
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    rows = await effects.invocation_store.list_effect(
        run_id="run-1",
        node_run_id="node-1",
        binding_id=binding.binding_id,
        effect_key=effect_key_for(TOOL_ID, {"item_id": "42"}),
    )
    assert rows, "the cancelled call must leave its durable row"
    assert rows[-1].status is InvocationStatus.UNKNOWN


# ---------------------------------------------------------------------------
# 5. Compile-time fail-closed validation of the descriptor contract.
# ---------------------------------------------------------------------------


async def test_descriptor_validation_is_fail_closed() -> None:
    from maistro.extensions.tool_skill import ExtensionContract

    contract = ExtensionContract.from_manifest(manifest_document(), digest="cafe01")
    base = entrypoint_document()

    def document_with(operation_patch: dict[str, Any]) -> dict[str, Any]:
        document = json.loads(json.dumps(base))
        document["operation"].update(operation_patch)
        return document

    def patch_parameters(document: dict[str, Any], parameters: dict[str, Any]) -> dict[str, Any]:
        document["operation"]["parameters"] = parameters
        return document

    cases: list[tuple[str, dict[str, Any], str]] = [
        ("unknown method", document_with({"method": "TRACE"}), "method"),
        (
            "mutating method under a read-only declaration",
            document_with({"method": "POST"}),
            "contradicts the approved manifest",
        ),
        ("missing origin", document_with({"origin": ""}), "origin"),
        (
            "non-origin URL",
            document_with({"origin": "https://api.example.com/path"}),
            "bare origin",
        ),
        (
            "origin outside network.allow",
            document_with({"origin": "https://other.example.net"}),
            "network.allow",
        ),
        ("path not absolute", document_with({"path": "items/{item_id}"}), "absolute path"),
        (
            "undeclared placeholder",
            document_with({"path": "/items/{item_id}/{other}"}),
            "not declared as path parameters",
        ),
        (
            "unknown parameter type",
            patch_parameters(
                document_with({}),
                {"item_id": {"in": "path", "type": "template", "required": True}},
            ),
            "structured conversions only",
        ),
        (
            "implicit requiredness",
            patch_parameters(document_with({}), {"item_id": {"in": "path", "type": "string"}}),
            "explicit",
        ),
        (
            "optional path parameter",
            patch_parameters(
                document_with({}),
                {"item_id": {"in": "path", "type": "string", "required": False}},
            ),
            "must be required",
        ),
        (
            "required parameter carrying a default",
            patch_parameters(
                document_with({}),
                {"item_id": {"in": "path", "type": "string", "required": True, "default": "1"}},
            ),
            "cannot carry a default",
        ),
        (
            "query mapping to a non-query parameter",
            document_with({"query": {"limit": "item_id"}}),
            "not a declared query parameter",
        ),
        (
            "undeclared secret reference",
            document_with({"secret": {"name": "OTHER_TOKEN", "header": "X-Key"}}),
            "not one of the approved manifest",
        ),
        (
            "secret value instead of a reference",
            document_with({"secret": {"name": "lowercase", "header": "X-Key"}}),
            "env-style",
        ),
        (
            "non-string static header",
            document_with({"headers": {"Accept": 7}}),
            "name/value pairs",
        ),
        (
            "non-boolean json expectation",
            document_with({"response": {"json": "yes"}}),
            "boolean",
        ),
        (
            "status out of range",
            document_with({"response": {"status": [999]}}),
            "100-599",
        ),
    ]

    for why, document, match in cases:
        catalog = ExtensionToolCatalog()
        with pytest.raises(HttpOperationError, match=match) as excinfo:
            compile_http_operation(
                contract,
                document,
                catalog=catalog,
                transport=RecordingTransport(),
                secret_source=MappingSecrets({}),
            )
        assert contract.extension_id in str(excinfo.value), why
        assert catalog.get(TOOL_ID) is None, why


async def test_a_document_without_an_operation_object_is_refused() -> None:
    from maistro.extensions.tool_skill import ExtensionContract

    document = entrypoint_document()
    del document["operation"]
    catalog = ExtensionToolCatalog()
    with pytest.raises(HttpOperationError, match="required to be an object"):
        compile_http_operation(
            ExtensionContract.from_manifest(manifest_document(), digest="cafe01"),
            document,
            catalog=catalog,
            transport=RecordingTransport(),
            secret_source=MappingSecrets({}),
        )
    assert catalog.get(TOOL_ID) is None


@pytest.mark.parametrize(
    "patch",
    [
        {"origin": "https://api.example.com?override=1"},
        {"origin": "https://api.example.com#fragment"},
        {"path": "/items/../{item_id}"},
        {"path": "/items/%2e%2e/{item_id}"},
        {"path": "//items/{item_id}"},
        {"path": "/items/{item_id}?override=1"},
        {"path": "/items/{item_id}#fragment"},
        {"path": "/items\\\\{item_id}"},
        {"headers": {"Host": "other.example.net"}},
        {"headers": {"Accept": "application/json\r\nHost: other.example.net"}},
        {"secret": {"name": "ACME_READER_TOKEN", "header": "Host"}},
    ],
)
async def test_descriptor_cannot_override_route_or_header_authority(patch) -> None:
    from maistro.extensions.tool_skill import ExtensionContract

    document = entrypoint_document()
    document["operation"].update(patch)
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    with pytest.raises(HttpOperationError):
        compile_http_operation(
            ExtensionContract.from_manifest(manifest_document(), digest="cafe01"),
            document,
            catalog=catalog,
            transport=transport,
            secret_source=MappingSecrets({}),
        )
    assert catalog.get(TOOL_ID) is None
    assert transport.requests == []


async def test_manifest_without_the_network_capability_cannot_compile() -> None:
    from maistro.extensions.tool_skill import ExtensionContract

    manifest = manifest_document()
    manifest["capabilities"] = ["workspace.read"]
    manifest["network"] = {"allow": ["api.example.com"]}
    contract = ExtensionContract.from_manifest(manifest, digest="cafe01")
    with pytest.raises(HttpOperationError, match=r"network\.outbound"):
        compile_http_operation(
            contract,
            entrypoint_document(),
            catalog=ExtensionToolCatalog(),
            transport=RecordingTransport(),
            secret_source=MappingSecrets({}),
        )


# ---------------------------------------------------------------------------
# 6. The production transport raises the typed reachability families.
# ---------------------------------------------------------------------------


async def test_shared_client_transport_maps_connection_failures() -> None:
    import httpx

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    transport = SharedClientTransport()
    from maistro.http import override_transport

    with override_transport(httpx.MockTransport(refused)), pytest.raises(Exception) as unreachable:
        await transport.request("GET", "https://unit.test.example/x", headers={})
    assert "http_operation_unreachable" in str(unreachable.value)

    def interrupted(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("died mid-response", request=request)

    with override_transport(httpx.MockTransport(interrupted)), pytest.raises(Exception) as unknown:
        await transport.request("GET", "https://unit.test.example/x", headers={})
    assert "http_operation_unknown" in str(unknown.value)


async def test_shared_client_transport_returns_the_completed_exchange() -> None:
    import httpx

    def ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b'{"fine": 1}')

    transport = SharedClientTransport()
    from maistro.http import override_transport

    with override_transport(httpx.MockTransport(ok)):
        response = await transport.request("GET", "https://unit.test.example/x", headers={})
    assert response.status == 200
    assert response.content == b'{"fine": 1}'
    assert "content-length" in response.headers


async def test_outbound_policy_refuses_a_blocked_origin_before_transport() -> None:
    """An extension-declared origin gets no allowance: the shared pool's one
    outbound policy still validates it, so a loopback target is refused as
    the provably-no-effect family."""
    from maistro.extensions.tool_skill import OperationUnreachable

    transport = SharedClientTransport()
    with pytest.raises(OperationUnreachable, match="outbound policy"):
        await transport.request("GET", "http://169.254.169.254/latest/meta-data", headers={})


# ---------------------------------------------------------------------------
# 7. The dispatch revalidates the Binding's compiled authority.
# ---------------------------------------------------------------------------


def _rebind(operation_mutation: Mapping[str, Any]) -> Callable[[Any], Any]:
    """A Binding copied from the issued one with its authority fragment edited."""

    def mutate(binding: Any) -> Any:
        config = json.loads(json.dumps(binding.config))
        config[OPERATION_CONFIG_KEY].update(operation_mutation)
        return binding.model_copy(update={"config": config})

    return mutate


def _drop_authority_fragment(binding: Any) -> Any:
    config = json.loads(json.dumps(binding.config))
    config.pop(OPERATION_CONFIG_KEY)
    return binding.model_copy(update={"config": config})


def _replace_authority_fragment(binding: Any) -> Any:
    config = json.loads(json.dumps(binding.config))
    config[OPERATION_CONFIG_KEY] = {"origin": "https://api.example.com:443"}
    return binding.model_copy(update={"config": config})


def _authority_refusal_cases() -> list[tuple[str, Callable[[Any], Any]]]:
    return [
        ("altered origin", _rebind({"origin": "https://other.example.net"})),
        ("altered method", _rebind({"method": "POST"})),
        ("altered path", _rebind({"path": "/items/other/{item_id}"})),
        ("narrowed secret reference", _rebind({"secret_ref": ""})),
        ("flipped json expectation", _rebind({"expects_json": False})),
        ("narrowed query mapping", _rebind({"query": {"limit": "limit"}})),
        ("widened success statuses", _rebind({"success_statuses": [200, 403]})),
        ("undeclared authority key", _rebind({"undeclared": "fact"})),
        ("removed authority fragment", _drop_authority_fragment),
        ("replaced authority fragment", _replace_authority_fragment),
    ]


@pytest.mark.parametrize(("why", "mutate"), _authority_refusal_cases())
async def test_dispatch_refuses_a_binding_that_loses_the_compiled_authority(
    why: str, mutate: Callable[[Any], Any]
) -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = mutate(binding_for(compiled, catalog))

    with pytest.raises(BindingAuthorityError, match=TOOL_ID):
        await compiled.invoke(
            effects,
            binding,
            {"item_id": "42"},
            run_id="run-1",
            node_run_id="node-1",
            attempt_id="attempt-1",
        )

    # Refused before any transport and before any policy decision: the
    # durable artifact and the handler cannot disagree even for one row.
    assert transport.requests == [], why
    rows = await effects.invocation_store.list_effect(
        run_id="run-1",
        node_run_id="node-1",
        binding_id=binding.binding_id,
        effect_key=effect_key_for(TOOL_ID, {"item_id": "42"}),
    )
    assert rows == [], why
    policy_events = [
        event
        for event in await effects.event_store.list_stream(f"workspace:{WORKSPACE}")
        if event.type == "capability.invocation.policy_decision"
    ]
    assert policy_events == [], why


async def test_runner_refuses_a_binding_that_loses_the_compiled_authority() -> None:
    """The authority check lives in the canonical seam, so the name-based
    entry the model-facing surface calls refuses it too."""
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)
    config = json.loads(json.dumps(binding.config))
    config[OPERATION_CONFIG_KEY]["origin"] = "https://other.example.net"
    narrowed = binding.model_copy(update={"config": config})

    runner = ExtensionToolRunner(
        effects, catalog, access=ToolAccessPolicy(workspace_allowed=frozenset({TOOL_ID}))
    )
    with pytest.raises(BindingAuthorityError, match="origin"):
        await runner.invoke(
            TOOL_ID,
            narrowed,
            {"item_id": "42"},
            run_id="run-1",
            node_run_id="node-1",
            attempt_id="attempt-1",
        )
    assert transport.requests == []


async def test_the_issued_binding_carries_exactly_the_compiled_authority() -> None:
    """Positive control: the Binding the compile step issued survives a
    serialization round-trip and dispatches; a plain rehydrated copy is
    never mistaken for a tampered one."""
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    binding = binding_for(compiled, catalog)
    config = json.loads(json.dumps(binding.config))
    assert config[OPERATION_CONFIG_KEY] == {
        "origin": "https://api.example.com:443",
        "method": "GET",
        "path": "/items/{item_id}",
        "secret_ref": "ACME_READER_TOKEN",
        "secret_header": "Authorization",
        "query": {"limit": "limit", "verbose": "verbose"},
        "success_statuses": [200],
        "throttled_statuses": [429],
        "expects_json": True,
    }
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    outcome = await compiled.invoke(
        effects,
        binding.model_copy(update={"config": config}),
        {"item_id": "42"},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )
    assert outcome.success


# ---------------------------------------------------------------------------
# 8. Descriptor-contract edge refusals and structured conversions.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("patch", "match"),
    [
        ({"path": "/items/{item id}"}, "not a safe route"),
        ({"path": "/items/{item~id}"}, "not a valid identifier"),
        ({"parameters": {}}, "non-empty object"),
        ({"parameters": "nope"}, "non-empty object"),
        (
            {"parameters": {"item-id": {"in": "path", "type": "string", "required": True}}},
            "must be an identifier",
        ),
        ({"parameters": {"item_id": "path"}}, "must be an object"),
        (
            {"parameters": {"item_id": {"in": "header", "type": "string", "required": True}}},
            "'in'",
        ),
        (
            {
                "parameters": {
                    "item_id": {"in": "path", "type": "string", "required": True},
                    "extra": {"in": "path", "type": "string", "required": True},
                }
            },
            "path parameters never used",
        ),
        ({"query": "limit=limit"}, "must be an object"),
        ({"query": {"": "limit"}}, "non-empty strings"),
        ({"query": {"limit": "limit"}}, "never wired into"),
        ({"headers": "Accept: json"}, "must be an object"),
        ({"secret": "TOKEN"}, "must be an object with a 'name'"),
        (
            {"secret": {"name": "ACME_READER_TOKEN", "header": "Authorization", "prefix": 5}},
            "must be a string",
        ),
        (
            {
                "secret": {
                    "name": "ACME_READER_TOKEN",
                    "header": "Authorization",
                    "prefix": "Bearer\n",
                }
            },
            "prefix is not safe",
        ),
        ({"secret": {"name": "ACME_READER_TOKEN"}}, "header is required"),
        ({"response": "ok"}, "must be an object"),
        ({"response": {"status": 200}}, "must be a list"),
        ({"response": {"throttled": "429"}}, "must be a list"),
        ({"origin": "ftp://api.example.com"}, r"http\(s\) origin"),
        ({"origin": "api.example.com"}, r"http\(s\) origin"),
    ],
)
async def test_descriptor_contract_edge_refusals(patch: Mapping[str, Any], match: str) -> None:
    from maistro.extensions.tool_skill import ExtensionContract

    document = entrypoint_document()
    document["operation"].update(patch)
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    with pytest.raises(HttpOperationError, match=match):
        compile_http_operation(
            ExtensionContract.from_manifest(manifest_document(), digest="cafe01"),
            document,
            catalog=catalog,
            transport=transport,
            secret_source=MappingSecrets({}),
        )
    assert catalog.get(TOOL_ID) is None
    assert transport.requests == []


async def test_omitted_descriptor_sections_take_their_declared_defaults() -> None:
    """Omitting headers, secret and response compiles: the descriptor then
    carries no static header, no secret material, and the default response
    contract (any 2xx, JSON, server-throttle statuses). A path-only
    parameter set may omit the query mapping entirely."""
    from maistro.extensions.tool_skill import ExtensionContract

    document = entrypoint_document()
    del document["operation"]["headers"]
    del document["operation"]["response"]
    del document["operation"]["secret"]
    del document["operation"]["query"]
    document["operation"]["parameters"] = {
        "item_id": {"in": "path", "type": "string", "required": True}
    }
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport(
        script=[OperationResponse(200, {}, b'{"ok": true}'), OperationResponse(500, {}, b"{}")]
    )
    compiled = compile_http_operation(
        ExtensionContract.from_manifest(manifest_document(), digest="cafe01"),
        document,
        catalog=catalog,
        transport=transport,
        secret_source=MappingSecrets({}),
    )
    assert compiled.descriptor.headers == {}
    assert compiled.descriptor.secret_ref == ""
    assert compiled.descriptor.success_statuses == ()
    assert compiled.descriptor.throttled_statuses == frozenset({429})
    assert compiled.descriptor.expects_json is True

    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)
    outcome = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42"},
        run_id="run-1",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )
    assert outcome.success
    assert transport.requests[0][2] == {}
    # With no declared success statuses the contract is any 2xx.
    refused = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42"},
        run_id="run-2",
        node_run_id="node-1",
        attempt_id="attempt-1",
    )
    assert refused.status is InvocationStatus.FAILED
    assert "expected=2xx" in refused.error


async def test_structured_conversions_refuse_undeclared_shapes_before_transport() -> None:
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, MappingSecrets({"ACME_READER_TOKEN": "t"}))
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    # A string parameter rejects a non-string argument.
    outcome = await compiled.invoke(
        effects, binding, {"item_id": 42}, run_id="run-1", node_run_id="n", attempt_id="a"
    )
    assert transport.requests == []
    assert outcome.status is InvocationStatus.FAILED
    assert outcome.error.startswith("http_operation_input_rejected")
    assert "expected a string" in outcome.error

    # Boolean conversions are total over their declared forms only.
    ok = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42", "verbose": 1},
        run_id="run-2",
        node_run_id="n",
        attempt_id="a",
    )
    assert ok.success
    assert transport.requests[-1][1].endswith("verbose=true")
    ok = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42", "verbose": "false"},
        run_id="run-3",
        node_run_id="n",
        attempt_id="a",
    )
    assert ok.success
    assert transport.requests[-1][1].endswith("verbose=false")
    sent = len(transport.requests)
    outcome = await compiled.invoke(
        effects,
        binding,
        {"item_id": "42", "verbose": "yes"},
        run_id="run-4",
        node_run_id="n",
        attempt_id="a",
    )
    assert len(transport.requests) == sent
    assert "expected a boolean" in outcome.error


async def test_number_parameter_converts_only_declared_numeric_forms() -> None:
    from maistro.extensions.tool_skill import ExtensionContract

    document = entrypoint_document()
    document["operation"]["parameters"]["limit"]["type"] = "number"
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = compile_http_operation(
        ExtensionContract.from_manifest(manifest_document(), digest="cafe01"),
        document,
        catalog=catalog,
        transport=transport,
        secret_source=MappingSecrets({"ACME_READER_TOKEN": "t"}),
    )
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)

    ok = await compiled.invoke(
        effects,
        binding,
        {"item_id": "7", "limit": "5.5"},
        run_id="run-1",
        node_run_id="n",
        attempt_id="a",
    )
    assert ok.success
    assert transport.requests[-1][1].endswith("limit=5.5")
    ok = await compiled.invoke(
        effects,
        binding,
        {"item_id": "7", "limit": 3},
        run_id="run-2",
        node_run_id="n",
        attempt_id="a",
    )
    assert ok.success
    assert transport.requests[-1][1].endswith("limit=3.0")
    for why, bad, run_id in (
        ("booleans are not numbers", True, "run-3"),
        ("words are not numbers", "abc", "run-4"),
    ):
        sent = len(transport.requests)
        outcome = await compiled.invoke(
            effects,
            binding,
            {"item_id": "7", "limit": bad},
            run_id=run_id,
            node_run_id="n",
            attempt_id="a",
        )
        assert len(transport.requests) == sent, why
        assert outcome.status is InvocationStatus.FAILED, why
        assert "expected a number" in outcome.error, why


async def test_response_json_false_returns_the_decoded_text_body() -> None:
    from maistro.extensions.tool_skill import ExtensionContract

    document = entrypoint_document()
    document["operation"]["response"] = {"status": [200], "json": False}
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport(script=[OperationResponse(200, {}, b"plain text")])
    compiled = compile_http_operation(
        ExtensionContract.from_manifest(manifest_document(), digest="cafe01"),
        document,
        catalog=catalog,
        transport=transport,
        secret_source=MappingSecrets({"ACME_READER_TOKEN": "t"}),
    )
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)
    outcome = await compiled.invoke(
        effects, binding, {"item_id": "42"}, run_id="run-1", node_run_id="n", attempt_id="a"
    )
    assert outcome.success
    assert outcome.result == {"status": 200, "body": "plain text"}


async def test_env_secret_source_resolves_the_bound_reference_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The environment-backed source supplies the value just in time; an
    unbound reference is still refused before transport."""
    catalog = ExtensionToolCatalog()
    transport = RecordingTransport()
    compiled = install(catalog, transport, EnvSecretSource())
    monkeypatch.setenv("ACME_READER_TOKEN", "from-env")
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    binding = binding_for(compiled, catalog)
    outcome = await compiled.invoke(
        effects, binding, {"item_id": "42"}, run_id="run-1", node_run_id="n", attempt_id="a"
    )
    assert outcome.success
    assert transport.requests[0][2]["Authorization"] == "Bearer from-env"

    monkeypatch.delenv("ACME_READER_TOKEN")
    outcome = await compiled.invoke(
        effects, binding, {"item_id": "42"}, run_id="run-2", node_run_id="n", attempt_id="a"
    )
    assert outcome.error.startswith("http_operation_secret_unbound")
    assert len(transport.requests) == 1


def test_rendered_url_may_not_leave_the_bound_origin() -> None:
    """Defense-in-depth at the URL builder: even a descriptor whose origin
    was never normalized (a state the compile contract cannot produce) is
    refused when its rendered URL normalizes differently."""
    descriptor = HttpOperationDescriptor(
        method="GET",
        origin="https://api.example.com",
        path="/items/{item_id}",
        parameters={
            "item_id": OperationParameter(
                location="path", type="string", required=True, default=None
            )
        },
        query=(),
        headers={},
        secret_ref="",
        secret_header="",
        secret_prefix="",
        success_statuses=(),
        throttled_statuses=frozenset({429}),
        expects_json=True,
    )
    with pytest.raises(OperationInputRejected, match="left the locally bound resource origin"):
        _build_url(descriptor, {"item_id": "42"})
