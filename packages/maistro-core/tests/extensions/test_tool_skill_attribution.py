"""Attribution through the third-party tool execution seam (M9-I1, #976).

The provider-adapter path already carries ``extension-attribution:v1`` into
Invocation snapshots and terminal audit events (SPEC-102426-976a). The tool
seam — ``Capability -> Provider -> Binding -> Invocation`` for every
third-party tool call — is the remaining extension execution path where an
effect must name the exact package that caused it. These tests pin that seam
end to end, each test naming the criterion it proves:

- **exact identity on every evidence surface** (AC-1): a registration
  carrying the install-record attribution stamps the version-tagged payload
  into the Binding, the Invocation's resolved snapshot, the terminal audit
  event's ``provenance["extension"]``, and the caller-facing outcome — while
  a registration whose attribution names a different id/version/publisher/
  manifest digest is refused, never silently narrowed;
- **survives the hop to the snapshot** (AC-2): a caller passing a bare
  Binding (no config payload) still produces fully attributed evidence,
  because the identity the resolved provider declares is the authority —
  the same rule declaring provider adapters follow;
- **no parallel correlation identity** (AC-3): the attributed event keeps
  every canonical correlation field (Run/NodeRun/Attempt/Invocation,
  ``correlation_id`` = Run id) untouched, and a tool registered without an
  install identity emits no extension provenance at all;
- **historical readability** (AC-4): the stored payload decodes with no
  catalog, no registry, and no registered tool — after an upgrade and after
  removal;
- **no secrets** (AC-5): the dispatch log line carries the closed identity
  field set only.

Every test drives the real governed seam via ``new_in_memory_effect_context``
(policy allow) — the same composition production uses, in-memory stores
selected for lifetime only.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import replace
from typing import Any

import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import new_in_memory_effect_context
from maistro.capabilities.governed_invocation import InvocationPolicyContext
from maistro.capabilities.invocation import InvocationStatus
from maistro.events.envelope import EventEnvelope, InMemoryEventStore
from maistro.extensions import (
    ATTRIBUTION_FORMAT,
    ExtensionAttribution,
    attribution_from_install_record,
    attribution_from_payload,
    attribution_identity_key,
    log_fields_suffix,
)
from maistro.extensions.store import InMemoryExtensionInstallStore
from maistro.extensions.tool_skill import (
    ExtensionContract,
    ExtensionToolCatalog,
    ExtensionToolRunner,
    RegistrationError,
    ToolAccessPolicy,
    invoke_extension_tool,
)
from maistro.policy.types import Decision, PolicyVerdict

from .extension_fixtures import install_bundle

RUN_ID = "run-attr-1"
NODE_RUN_ID = "node-attr-1"
ATTEMPT_ID = "attempt-attr-1"
WORKSPACE = "ws-1"


async def _allow(binding: Any, request: Any, context: InvocationPolicyContext) -> PolicyVerdict:
    del binding, request, context
    return PolicyVerdict(Decision.ALLOW, reason="test allows", rule="test.allow")


async def _deny(binding: Any, request: Any, context: InvocationPolicyContext) -> PolicyVerdict:
    del binding, request, context
    return PolicyVerdict(Decision.DENY, reason="test denies", rule="test.deny")


async def _install_record_attribution() -> ExtensionAttribution:
    """An attribution built the way a host builds it: from the install record."""
    bundle = install_bundle(name="pub-1.ext-tool", version="1.0.0")
    store = InMemoryExtensionInstallStore()
    await store.register_publisher(bundle["publisher"])
    record = await store.record_install(bundle["request"], package_bytes=bundle["package_bytes"])
    return attribution_from_install_record(record, org_id="org-1", workspace_id=WORKSPACE)


def _counter_manifest() -> dict[str, object]:
    return {
        "id": "acme.counter",
        "publisher": "acme",
        "version": "2.0.0",
        "title": "Counter",
        "description": "Bumps a counter.",
        "contract": ">=1.0.0,<2.0.0",
        "family": "tool",
        "capabilities": ["workspace.write"],
        "effects": ["mutating"],
        "data": {"scopes": ["workspace"]},
        "entrypoint": {"module": "acme_counter.plugin", "object": "PLUGIN"},
    }


def _counter_entrypoint() -> dict[str, object]:
    return {
        "kind": "tool",
        "name": "acme.counter",
        "version": "2.0.0",
        "capabilities": ["workspace.write"],
        "handler": "bump",
    }


def _counter_manifest_digest() -> str:
    return hashlib.sha256(json.dumps(_counter_manifest(), sort_keys=True).encode()).hexdigest()


def _attributed_counter() -> ExtensionAttribution:
    return ExtensionAttribution(
        extension_id="acme.counter",
        version="2.0.0",
        publisher="acme",
        package_sha256="a" * 64,
        manifest_sha256=_counter_manifest_digest(),
    )


def _register_counter(
    attribution: ExtensionAttribution | None,
) -> tuple[ExtensionToolCatalog, Any]:
    """A counter tool registered with (or without) an install identity."""
    catalog = ExtensionToolCatalog()
    contract = ExtensionContract.from_manifest(
        _counter_manifest(), digest=_counter_manifest_digest()
    )

    async def bump(amount: int = 1) -> dict:
        return {"value": amount}

    tool = catalog.register(contract, _counter_entrypoint(), handler=bump, attribution=attribution)
    return catalog, tool


async def _completed_events(events: InMemoryEventStore) -> list[EventEnvelope]:
    stream = await events.list_stream(f"workspace:{WORKSPACE}")
    return [e for e in stream if e.type == "capability.invocation.completed"]


async def _invoke_counter(
    effects: Any,
    catalog: ExtensionToolCatalog,
    tool: Any,
    binding: Binding | None = None,
    arguments: dict[str, Any] | None = None,
) -> Any:
    if binding is None:
        binding = catalog.tool_binding(tool, workspace_id=WORKSPACE, project_id="pr-1")
    return await invoke_extension_tool(
        effects,
        tool,
        binding,
        arguments or {"amount": 1},
        run_id=RUN_ID,
        node_run_id=NODE_RUN_ID,
        attempt_id=ATTEMPT_ID,
        actor_id="user-1",
    )


# ---------------------------------------------------------------------------
# AC-1: registration validates the identity fail-closed
# ---------------------------------------------------------------------------


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-1")
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("extension_id", "other.tool"),
        ("version", "9.9.9"),
        ("publisher", "someone-else"),
    ],
)
async def test_registration_refuses_an_attribution_naming_a_different_identity(
    field: str, value: str
) -> None:
    """A payload naming another package is a registration error, not evidence."""
    catalog = ExtensionToolCatalog()
    contract = ExtensionContract.from_manifest(
        _counter_manifest(), digest=_counter_manifest_digest()
    )
    wrong = replace(_attributed_counter(), **{field: value})
    with pytest.raises(RegistrationError, match="attribution does not match"):
        catalog.register(
            contract,
            _counter_entrypoint(),
            handler=lambda: None,
            attribution=wrong,
        )


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-1")
async def test_registration_refuses_a_foreign_manifest_digest() -> None:
    """The manifest digest the contract snapshotted must be the payload's."""
    catalog = ExtensionToolCatalog()
    contract = ExtensionContract.from_manifest(_counter_manifest(), digest="f" * 64)
    wrong = replace(_attributed_counter(), manifest_sha256="e" * 64)
    with pytest.raises(RegistrationError, match="manifest digest"):
        catalog.register(
            contract,
            _counter_entrypoint(),
            handler=lambda: None,
            attribution=wrong,
        )


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-1")
async def test_tool_binding_carries_the_install_record_payload() -> None:
    """The Binding stamps the version-tagged payload; it decodes equal."""
    _catalog, tool = _register_counter(_attributed_counter())
    binding = _catalog.tool_binding(tool, workspace_id=WORKSPACE, project_id="pr-1")

    raw = binding.config["extension_attribution"]
    assert raw["format"] == ATTRIBUTION_FORMAT
    assert attribution_from_payload(raw) == _attributed_counter()
    # the host-computed facts stay beside the attribution payload
    assert binding.config["extension"] == "acme.counter"
    assert binding.config["version"] == "2.0.0"


# ---------------------------------------------------------------------------
# AC-1 + AC-3: the governed seam leaves the identity on canonical evidence,
# beside — never inside — the correlation namespace
# ---------------------------------------------------------------------------


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-1")
@pytest.mark.ac("SPEC-102426-976a/AC-3")
async def test_terminal_audit_event_names_the_exact_installed_package() -> None:
    """The terminal event carries provenance["extension"] and canonical ids."""
    catalog, tool = _register_counter(_attributed_counter())
    events = InMemoryEventStore()
    effects = new_in_memory_effect_context(policy_evaluator=_allow, event_store=events)

    outcome = await _invoke_counter(effects, catalog, tool, arguments={"amount": 2})
    assert outcome.status is InvocationStatus.COMPLETED
    assert outcome.invocation is not None
    assert outcome.attribution == _attributed_counter()

    terminal = await _completed_events(events)
    assert len(terminal) == 1
    event = terminal[0]
    # provenance names the exact installed identity
    assert event.provenance["extension"] == _attributed_counter().to_payload()
    assert attribution_from_payload(event.provenance["extension"]) == _attributed_counter()
    # …beside — never instead of — the canonical caller identity
    assert event.run_id == RUN_ID
    assert event.node_run_id == NODE_RUN_ID
    assert event.attempt_id == ATTEMPT_ID
    assert event.invocation_id == outcome.invocation_id
    assert event.workspace_id == WORKSPACE
    assert event.correlation_id == RUN_ID

    # the Invocation's own resolved snapshot carries the same identity
    snapshot_payload = outcome.invocation.binding.config.get("extension_attribution")
    assert snapshot_payload is not None
    assert attribution_from_payload(snapshot_payload) == _attributed_counter()


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-1")
async def test_policy_refusal_is_attributed_to_the_exact_identity() -> None:
    """A denied call is traceable to the package that attempted it."""
    catalog, tool = _register_counter(_attributed_counter())
    effects = new_in_memory_effect_context(policy_evaluator=_deny)

    outcome = await _invoke_counter(effects, catalog, tool)
    assert outcome.status is InvocationStatus.FAILED
    assert outcome.error_code == "policy_denied"
    assert outcome.attribution == _attributed_counter()
    assert outcome.invocation is None  # refused before dispatch: no Invocation


# ---------------------------------------------------------------------------
# AC-2: the identity the resolved provider declares is the snapshot authority
# ---------------------------------------------------------------------------


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-2")
async def test_bare_binding_still_snapshots_the_declared_identity() -> None:
    """A caller-supplied Binding without a payload yields attributed evidence.

    The registration's identity is declared on the resolver-side provider, so
    ``ResolvedBinding.from_provider`` captures it into the Invocation snapshot
    the same way it does for a declaring provider adapter — the identity of
    the registration that actually dispatched is the authority, not whatever
    the caller's Binding happened to carry.
    """
    catalog, tool = _register_counter(_attributed_counter())
    bare = Binding(
        workspace_id=WORKSPACE,
        project_id="pr-1",
        capability=tool.capability,
        config={},
    )
    events = InMemoryEventStore()
    effects = new_in_memory_effect_context(policy_evaluator=_allow, event_store=events)

    outcome = await _invoke_counter(effects, catalog, tool, binding=bare)
    assert outcome.status is InvocationStatus.COMPLETED
    assert outcome.invocation is not None
    snapshot_payload = outcome.invocation.binding.config.get("extension_attribution")
    assert snapshot_payload is not None
    assert attribution_from_payload(snapshot_payload) == _attributed_counter()

    terminal = await _completed_events(events)
    assert terminal[0].provenance["extension"] == _attributed_counter().to_payload()


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-2")
async def test_handler_provider_declares_the_registered_identity() -> None:
    """The resolver-side provider exposes the declaration surface verbatim."""
    from maistro.extensions.tool_skill.execution import _resolve_handler_provider

    _catalog, tool = _register_counter(_attributed_counter())
    provider = _resolve_handler_provider(tool)
    assert provider.extension_attribution == _attributed_counter()
    assert provider.slot == tool.capability
    assert provider.trust_tier == "extension"

    _catalog2, unattributed = _register_counter(None)
    assert _resolve_handler_provider(unattributed).extension_attribution is None


# ---------------------------------------------------------------------------
# AC-3: no attribution, no claim — undeclared identity leaves no provenance
# ---------------------------------------------------------------------------


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-3")
async def test_unattributed_tool_claims_no_extension_provenance() -> None:
    """Without a registered install identity, no surface invents one."""
    catalog, tool = _register_counter(None)
    binding = catalog.tool_binding(tool, workspace_id=WORKSPACE, project_id="pr-1")
    assert "extension_attribution" not in binding.config
    events = InMemoryEventStore()
    effects = new_in_memory_effect_context(policy_evaluator=_allow, event_store=events)

    outcome = await _invoke_counter(effects, catalog, tool, binding=binding)
    assert outcome.status is InvocationStatus.COMPLETED
    assert outcome.attribution is None
    invocation = outcome.invocation
    assert invocation is not None
    assert "extension_attribution" not in invocation.binding.config

    terminal = await _completed_events(events)
    assert "extension" not in terminal[0].provenance


# ---------------------------------------------------------------------------
# AC-4: historical evidence decodes after upgrade and removal
# ---------------------------------------------------------------------------


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-4")
async def test_event_evidence_decodes_after_upgrade_and_removal() -> None:
    """The stored payload decodes with no catalog, no registry, no tool.

    The active registration moves on (a different version under the same id,
    the way the install lifecycle replaces a package) and is then removed
    entirely; the evidence recorded before is decoded from its payload alone
    and names the exact package that caused the old effect.
    """
    catalog, tool = _register_counter(_attributed_counter())
    events = InMemoryEventStore()
    effects = new_in_memory_effect_context(policy_evaluator=_allow, event_store=events)
    await _invoke_counter(effects, catalog, tool)
    terminal = await _completed_events(events)
    stored_payload = terminal[0].provenance["extension"]

    # "upgrade": the active registration is replaced by a different version —
    # a fresh catalog, exactly what the install lifecycle produces; the old
    # catalog object (and its registration) is gone from the composition.
    upgraded_manifest = dict(_counter_manifest())
    upgraded_manifest["version"] = "3.0.0"
    upgraded_contract = ExtensionContract.from_manifest(upgraded_manifest, digest="c" * 64)
    upgraded_catalog = ExtensionToolCatalog()
    upgraded_catalog.register(
        upgraded_contract,
        {
            "kind": "tool",
            "name": "acme.counter",
            "version": "3.0.0",
            "capabilities": ["workspace.write"],
            "handler": "bump",
        },
        handler=lambda: None,
    )
    # …and then "removal": the active catalog forgets the tool entirely.
    del upgraded_catalog

    # historical evidence decodes with nothing present: no store, no registry
    decoded = attribution_from_payload(stored_payload)
    assert decoded == _attributed_counter()
    assert attribution_identity_key(decoded) == (
        "acme.counter",
        "2.0.0",
        "a" * 64,
        _counter_manifest_digest(),
    )


# ---------------------------------------------------------------------------
# AC-5: telemetry carries the closed identity field set, nothing else
# ---------------------------------------------------------------------------


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-5")
async def test_dispatch_log_line_carries_identity_and_no_secret_material(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The structured log line names identity only — no payload or secrets."""
    catalog, tool = _register_counter(_attributed_counter())
    effects = new_in_memory_effect_context(policy_evaluator=_allow)

    with caplog.at_level(logging.INFO, logger="maistro.extensions.tool_skill.execution"):
        await _invoke_counter(effects, catalog, tool, arguments={"amount": 7})

    lines = [record.getMessage() for record in caplog.records]
    assert lines, "the dispatch must emit its structured log line"
    expected = log_fields_suffix(_attributed_counter().to_log_fields())
    assert any(expected in line for line in lines)
    joined = "\n".join(lines)
    # identity only: no arguments, no result payload, no secret-shaped text
    assert "amount" not in joined
    assert "sk-" not in joined
    assert "Bearer" not in joined


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-3")
async def test_unattributed_dispatch_log_claims_no_identity(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Without a registered identity the log line claims none."""
    catalog, tool = _register_counter(None)
    effects = new_in_memory_effect_context(policy_evaluator=_allow)

    with caplog.at_level(logging.INFO, logger="maistro.extensions.tool_skill.execution"):
        await _invoke_counter(effects, catalog, tool)

    joined = "\n".join(record.getMessage() for record in caplog.records)
    assert "extension_id=" not in joined
    assert "no install-record attribution registered" in joined


# ---------------------------------------------------------------------------
# The install-record path end to end: record -> registration -> evidence
# ---------------------------------------------------------------------------


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-1")
async def test_install_record_attribution_flows_through_the_runner() -> None:
    """#976 end-to-end: install record -> registration -> governed evidence.

    The attribution is built the way a host builds it — from the canonical
    install record — and every evidence surface the model-facing runner
    produces names exactly that identity, keyed the same way the record is.
    """
    attribution = await _install_record_attribution()
    manifest_digest = attribution.manifest_sha256
    manifest = {
        "id": "pub-1.ext-tool",
        "publisher": "pub-1",
        "version": "1.0.0",
        "title": "Ext Tool",
        "description": "A governed extension tool registered from an install record.",
        "contract": ">=1.0.0,<2.0.0",
        "family": "tool",
        "capabilities": ["workspace.read"],
        "effects": ["read-only"],
        "data": {"scopes": ["workspace"]},
        "entrypoint": {"module": "ext_tool.plugin", "object": "PLUGIN"},
    }
    # the contract's snapshot is the record's manifest digest: the same bytes
    contract = ExtensionContract.from_manifest(manifest, digest=manifest_digest)

    async def echo(value: str = "") -> dict:
        return {"echo": value}

    catalog = ExtensionToolCatalog()
    tool = catalog.register(
        contract,
        {
            "kind": "tool",
            "name": "pub-1.ext-tool",
            "version": "1.0.0",
            "capabilities": ["workspace.read"],
            "handler": "echo",
        },
        handler=echo,
        attribution=attribution,
    )
    binding = catalog.tool_binding(tool, workspace_id=WORKSPACE, project_id="pr-1")
    events = InMemoryEventStore()
    effects = new_in_memory_effect_context(policy_evaluator=_allow, event_store=events)
    runner = ExtensionToolRunner(effects, catalog, access=ToolAccessPolicy({"pub-1.ext-tool"}))

    outcome = await runner.invoke(
        "pub-1.ext-tool",
        binding,
        {"value": "hello"},
        run_id=RUN_ID,
        node_run_id=NODE_RUN_ID,
        attempt_id=ATTEMPT_ID,
        actor_id="user-2",
    )
    assert outcome.status is InvocationStatus.COMPLETED
    assert outcome.attribution == attribution

    stream = await events.list_stream(f"workspace:{WORKSPACE}")
    terminal = [
        e
        for e in stream
        if isinstance(e, EventEnvelope) and e.type == "capability.invocation.completed"
    ]
    assert terminal, "the governed call must leave its terminal audit event"
    assert terminal[0].provenance["extension"] == attribution.to_payload()


# ---------------------------------------------------------------------------
# Replay attribution: a terminal row credits the package that produced it
# ---------------------------------------------------------------------------


def _upgraded_counter() -> tuple[ExtensionToolCatalog, Any, ExtensionAttribution]:
    """The replacement registration: same tool id, next installed identity."""
    manifest = dict(_counter_manifest())
    manifest["version"] = "3.0.0"
    attribution = ExtensionAttribution(
        extension_id="acme.counter",
        version="3.0.0",
        publisher="acme",
        package_sha256="b" * 64,
        manifest_sha256="c" * 64,
    )
    contract = ExtensionContract.from_manifest(manifest, digest="c" * 64)

    def bump(amount: int = 1) -> dict:
        raise AssertionError("the replacement handler must never run on a replay")

    catalog = ExtensionToolCatalog()
    tool = catalog.register(
        contract,
        {
            "kind": "tool",
            "name": "acme.counter",
            "version": "3.0.0",
            "capabilities": ["workspace.write"],
            "handler": "bump",
        },
        handler=bump,
        attribution=attribution,
    )
    return catalog, tool, attribution


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-1")
async def test_replay_after_re_registration_credits_the_original_package(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A replaced registration that keeps the Binding must not adopt old effects.

    ``invoke()`` returns completed history before resolving the current
    provider, so a replay names the previous package: the returned Invocation
    snapshot, the terminal audit event, the outcome, and the dispatch log all
    credit the identity the ledger recorded — never the replacement, whose
    handler did not run.
    """
    original = _attributed_counter()
    catalog, tool = _register_counter(original)
    binding = catalog.tool_binding(tool, workspace_id=WORKSPACE, project_id="pr-1")
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    first = await invoke_extension_tool(
        effects,
        tool,
        binding,
        {"amount": 5},
        run_id=RUN_ID,
        node_run_id=NODE_RUN_ID,
        attempt_id=ATTEMPT_ID,
    )
    assert first.status is InvocationStatus.COMPLETED

    _replacement_catalog, replacement, replacement_attribution = _upgraded_counter()
    with caplog.at_level(logging.INFO, logger="maistro.extensions.tool_skill.execution"):
        replay = await invoke_extension_tool(
            effects,
            replacement,
            binding,
            {"amount": 5},
            run_id=RUN_ID,
            node_run_id=NODE_RUN_ID,
            attempt_id="attempt-attr-2",
        )

    assert replay.status is InvocationStatus.COMPLETED
    assert replay.invocation_id == first.invocation_id
    assert replay.attribution == original
    snapshot_payload = replay.invocation.binding.config.get("extension_attribution")
    assert attribution_from_payload(snapshot_payload) == original
    joined = "\n".join(record.getMessage() for record in caplog.records)
    assert log_fields_suffix(original.to_log_fields()) in joined
    assert log_fields_suffix(replacement_attribution.to_log_fields()) not in joined


@pytest.mark.contract("boundary")
@pytest.mark.ac("SPEC-102426-976a/AC-3")
async def test_replay_of_unattributed_history_stays_unattributed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """History recorded before identity existed stays unattributed.

    The replacement registration is fully attributed, but the replayed row's
    snapshot carries no payload: the outcome decodes to ``None`` and the log
    line claims no identity rather than retroactively adopting one.
    """
    catalog, tool = _register_counter(None)
    binding = catalog.tool_binding(tool, workspace_id=WORKSPACE, project_id="pr-1")
    effects = new_in_memory_effect_context(policy_evaluator=_allow)
    first = await invoke_extension_tool(
        effects,
        tool,
        binding,
        {"amount": 2},
        run_id=RUN_ID,
        node_run_id=NODE_RUN_ID,
        attempt_id=ATTEMPT_ID,
    )
    assert first.status is InvocationStatus.COMPLETED

    _replacement_catalog, replacement, _ = _upgraded_counter()
    with caplog.at_level(logging.INFO, logger="maistro.extensions.tool_skill.execution"):
        replay = await invoke_extension_tool(
            effects,
            replacement,
            binding,
            {"amount": 2},
            run_id=RUN_ID,
            node_run_id=NODE_RUN_ID,
            attempt_id="attempt-attr-2",
        )

    assert replay.status is InvocationStatus.COMPLETED
    assert replay.invocation_id == first.invocation_id
    assert replay.attribution is None
    assert "extension_attribution" not in replay.invocation.binding.config
    joined = "\n".join(record.getMessage() for record in caplog.records)
    assert "extension_id=" not in joined
    assert "no install-record attribution registered" in joined
