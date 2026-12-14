"""Idempotency conformance for every node declared IDEMPOTENT (#1194).

``ReplaySemantics.IDEMPOTENT`` is a contract, not a palette label: a node
declaring it claims that executing it repeatedly against the same logical
input/state leaves **one** resulting side effect. This suite executes each
registered IDEMPOTENT kind twice against the same logical Run/node context
(the second reach carrying a different physical ``node_run_id``, the shape a
lease-loss retry produces) and observes the effect channel directly.

The sweep test at the bottom ties the registry to the case table: a kind that
declares IDEMPOTENT without a conformance case here fails the suite, so the
claim cannot silently grow ahead of its proof.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import (
    CapabilityEffectContext,
    binding_scope_policy,
    new_in_memory_effect_context,
)
from maistro.credentials.types import CredentialRecord
from maistro.graph.nodes import get_node, list_kinds
from maistro.graph.nodes.base import NodeContext, ReplaySemantics
from maistro.graph.types import GraphBlackboard


def _ctx(*, node_run_id: str) -> NodeContext:
    return NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id="node-1",
        node_run_id=node_run_id,
        attempt_id=f"attempt-{node_run_id}",
        # Governed poll nodes resolve their Binding by scope (#1195), so the
        # conformance context has to carry the same Workspace/Project the
        # Binding was registered under.
        workspace_id="ws-1",
        project_id="project-1",
        blackboard=GraphBlackboard(task_objective="conformance", workspace=""),
    )


def _idempotent_kinds() -> set[str]:
    """The kinds the registry currently declares IDEMPOTENT."""
    return {
        kind
        for kind in list_kinds()
        if get_node(kind).replay_semantics is ReplaySemantics.IDEMPOTENT
    }


# --- per-kind cases ---------------------------------------------------------
#
# Each case executes one IDEMPOTENT kind twice against the same logical
# input/state and returns what it observed, so the shared assertions below can
# check the contract on the node's own effect channel.


def _patch_read_only_transport(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any], seen: dict[str, Any]
) -> None:
    """Patch httpx so a polled system returns ``payload`` and records methods.

    Every mutating verb records a failing observation: a poll's idempotency
    claim is exactly that its replay never mutates the remote system.
    """

    class _Resp:
        status_code = 200

        def json(self) -> Any:
            return payload

    class _Client:
        #: The shared-client pool reads this on a cache hit.
        is_closed = False

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *args: Any) -> None:
            pass

        async def get(self, url: str, **kwargs: Any) -> _Resp:
            seen.setdefault("methods", []).append("GET")
            seen["url"] = url
            return _Resp()

    for verb in ("post", "patch", "put", "delete"):

        def _make_mutate(verb_name: str) -> Any:

            async def _mutate(url: str, **kwargs: Any) -> _Resp:
                seen.setdefault("methods", []).append(verb_name.upper())
                raise AssertionError(f"idempotent replay issued a mutating {verb_name} to {url}")

            return _mutate

        setattr(_Client, verb, _make_mutate(verb))

    monkeypatch.setattr(httpx, "AsyncClient", _Client)


def _jira_issue_payload() -> dict[str, Any]:
    return {
        "issues": [
            {
                "key": "P-100",
                "fields": {
                    "summary": "Migrate auth to MyID",
                    "status": {"name": "In Progress"},
                    "updated": "2026-05-22T08:00:00.000+0000",
                    "issuetype": {"name": "Epic"},
                },
            }
        ]
    }


def _subtask_payload(all_done: bool = True) -> dict[str, Any]:
    status = "Done" if all_done else "Open"
    return {
        "fields": {
            "subtasks": [
                {"key": "P-100-1", "fields": {"summary": "s1", "status": {"name": status}}},
                {"key": "P-100-2", "fields": {"summary": "s2", "status": {"name": status}}},
            ]
        }
    }


# Governed shape (#1195): node input names the Binding and the business
# parameters; endpoint config and credentials live on the Binding itself.
_JQL_INPUTS: dict[str, Any] = {
    "binding_id": "jira-binding",
    "jql": "assignee=currentUser() AND resolution=Unresolved",
}

_SUBTASK_INPUTS: dict[str, Any] = {
    "binding_id": "jira-binding",
    "parent_key": "P-100",
    "poll_interval_seconds": 5,
}

_AIRTABLE_INPUTS: dict[str, Any] = {
    "binding_id": "airtable-binding",
    "base_id": "appXYZ",
    "table": "Initiatives",
}


_POLL_BINDINGS: dict[str, tuple[str, str, dict[str, Any]]] = {
    # kind -> (capability, provider, binding config)
    "jira.poll": (
        "jira.search",
        "jira",
        {"base_url": "https://jira.example.com", "flavor": "server"},
    ),
    "jira.wait_for_subtasks": (
        "jira.subtasks",
        "jira",
        {"base_url": "https://jira.example.com", "flavor": "server"},
    ),
    "airtable.poll": ("airtable.records", "airtable", {}),
}


async def _governed_effects(kind: str) -> CapabilityEffectContext:
    """A composition root with the Binding these governed poll nodes need."""

    capability, provider, config = _POLL_BINDINGS[kind]
    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    await effects.bindings.put(
        Binding(
            binding_id=f"{provider}-binding",
            workspace_id="ws-1",
            project_id="project-1",
            node_id="node-1",
            capability=capability,
            provider_name=provider,
            config=config,
            credential_refs=(f"{provider}-key",),
        )
    )
    effects.credentials.add(
        workspace_id="ws-1",
        project_id="project-1",
        record=CredentialRecord(
            key_id=f"{provider}-key", provider=provider, api_key=f"secret-{provider}"
        ),
    )
    return effects


async def _run_poll_kind(
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    inputs: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    _patch_read_only_transport(monkeypatch, payload, seen)
    node = get_node(kind)(effect_context=await _governed_effects(kind))
    first = await node.run(inputs, _ctx(node_run_id="node-run-1"))
    second = await node.run(inputs, _ctx(node_run_id="node-run-retry-2"))
    return {"first": first, "second": second, "http": seen}


# --- the conformance cases --------------------------------------------------


@pytest.mark.asyncio
async def test_dashboard_append_section_replay_leaves_one_section() -> None:
    """The one durable-state IDEMPOTENT kind upserts; replay appends nothing."""
    kind = "dashboard.append_section"
    first_ctx = _ctx(node_run_id="node-run-1")
    bb = first_ctx.blackboard
    assert isinstance(bb, GraphBlackboard)
    # Same logical context, new physical visit: exactly what a retry gets.
    retry_ctx = first_ctx.model_copy(update={"node_run_id": "node-run-retry-2"})
    node = get_node(kind)()
    inputs = {"dashboard_id": "daily-status", "section_title": "Jira", "markdown": "ready"}

    first = await node.run(inputs, first_ctx)
    second = await node.run(inputs, retry_ctx)

    assert first.success and second.success
    out_model = node.output_schema
    assert isinstance(first.output, out_model) and isinstance(second.output, out_model)
    assert first.output.section_id == second.output.section_id
    sections = bb.metadata["dashboard:daily-status"]["sections"]
    assert len(sections) == 1, "replay appended a duplicate section"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "inputs", "payload"),
    [
        ("jira.poll", _JQL_INPUTS, _jira_issue_payload()),
        ("airtable.poll", _AIRTABLE_INPUTS, {"records": []}),
        ("jira.wait_for_subtasks", _SUBTASK_INPUTS, _subtask_payload(all_done=True)),
    ],
)
async def test_poll_replay_is_read_only_and_stable(
    monkeypatch: pytest.MonkeyPatch, kind: str, inputs: dict[str, Any], payload: dict[str, Any]
) -> None:
    observed = await _run_poll_kind(monkeypatch, kind, inputs, payload)
    assert observed["first"].success and observed["second"].success
    # A poll's effect channel is the outbound transport: replaying it must
    # never mutate the remote system, whatever else happens.
    methods = observed["http"]["methods"]
    assert methods, "the node never reached its declared external system"
    assert all(method == "GET" for method in methods), (
        f"{kind} replay issued a mutating transport call: {methods}"
    )
    assert observed["second"].output == observed["first"].output


@pytest.mark.asyncio
async def test_design_explore_replay_leaves_one_wave_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The explore coordinator's effect channel is authorization, not a model call.

    ``design.explore`` declares IDEMPOTENT: the coordinator authorizes the wave
    and emits the wave envelope, and the wave's Invocations belong to the
    thesis slots. Replaying it against the same logical input must therefore
    resolve the same authorized Binding, produce the same envelope, and
    dispatch no model work at all.
    """
    from maistro.capabilities.model_chat import MODEL_CHAT_CAPABILITY
    from maistro_design.explore import DesignExploreNode

    seen: dict[str, Any] = {}
    _patch_read_only_transport(monkeypatch, {"choices": []}, seen)

    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    await effects.bindings.put(
        Binding(
            binding_id="design-model-binding",
            workspace_id="ws-1",
            project_id="project-1",
            node_id="node-1",
            capability=MODEL_CHAT_CAPABILITY,
            provider_name="openai",
            config={},
            credential_refs=("openai-key",),
        )
    )
    node = DesignExploreNode(effect_context=effects)
    inputs = {
        "goal_id": "goal-1",
        "goal_revision": 3,
        "goal_desired_state": "A compelling design thesis",
        "goal_success_conditions": ["clear narrative"],
        "rubric_id": "rubric-1",
        "rubric_revision": 2,
        "rubric_criteria": "novelty 0.5; gate: all",
        "width": 2,
        "binding_id": "design-model-binding",
    }

    first = await node.run(inputs, _ctx(node_run_id="node-run-1"))
    second = await node.run(inputs, _ctx(node_run_id="node-run-retry-2"))

    assert first.success and second.success
    out_model = node.output_schema
    assert isinstance(first.output, out_model) and isinstance(second.output, out_model)
    # The replay produces the same wave envelope — one wave, not two.
    assert first.output == second.output
    assert first.output.authorized_binding_id == "design-model-binding"
    # And the coordinator authorizes; it never dispatches a model call.
    assert seen.get("methods", []) == [], "the coordinator reached the model host"
    # No Invocation was recorded either: the wave's model work belongs to the
    # thesis slots, not to the coordinator that plans the wave.
    ledger = getattr(effects.invocation_store, "_items", None)
    assert ledger is not None, "the in-memory Invocation ledger is not observable"
    assert not ledger, sorted(ledger)


@pytest.mark.asyncio
async def test_fusion_test_run_replay_is_stable() -> None:
    """The stage-2 test runner replays its recorded verdicts byte-identically.

    Both lanes take the runner's deterministic absent-worktree paths, so the
    two executions observe identical results without paying a pytest run.
    The subprocess path's replay stability is bounded by the runner's own
    output; the IDEMPOTENT claim it owes is the recorded verdict, which is
    what replay must reproduce.
    """
    import os
    import tempfile

    kind = "fusion.test_run"
    node = get_node(kind)()
    inputs = {
        "lanes": [
            {
                "lane_id": "lane-a",
                "worktree_path": os.path.join(
                    tempfile.gettempdir(), "fusion-conformance-absent-lane-a"
                ),
            },
            {"lane_id": "lane-b"},
        ],
        "required_test_patterns": ["test_*.py"],
        "timeout_seconds": 30,
    }

    first = await node.run(inputs, _ctx(node_run_id="node-run-1"))
    second = await node.run(inputs, _ctx(node_run_id="node-run-retry-2"))

    assert first.success and second.success
    out_model = node.output_schema
    assert isinstance(first.output, out_model) and isinstance(second.output, out_model)
    assert second.output == first.output
    # The absent worktrees took the runner's deterministic not-found paths.
    assert [r.output for r in first.output.test_results] == [
        "Worktree does not exist\nWorktree does not exist",
        "",
    ]
    assert [r.error for r in first.output.test_results] == [None, "No worktree path"]
    assert all(not r.required_tests_passed for r in second.output.test_results)


# --- the registry sweep -----------------------------------------------------


@pytest.mark.asyncio
async def test_discovery_source_fetch_replay_is_read_only_and_stable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The discovery fetch poll: replay re-GETs the declared source only."""
    kind = "discovery.source_fetch"
    rss = (
        '<rss version="2.0"><channel>'
        "<item><title>Tripod</title><link>https://feeds.example.com/t</link>"
        "<guid>t1</guid><description>x</description></item>"
        "</channel></rss>"
    )
    seen: dict[str, Any] = {}

    class _Resp:
        status_code = 200
        headers = {"content-type": "application/rss+xml"}  # noqa: RUF012 - response stub
        text = rss

    class _Client:
        is_closed = False

        def __init__(self, *args: Any, **kwargs: Any) -> None: ...

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *args: Any) -> None: ...

        async def get(self, url: str, **kwargs: Any) -> _Resp:
            seen.setdefault("methods", []).append("GET")
            seen["url"] = url
            return _Resp()

    for verb in ("post", "patch", "put", "delete"):

        def _make_mutate(verb_name: str) -> Any:

            async def _mutate(url: str, **kwargs: Any) -> _Resp:
                seen.setdefault("methods", []).append(verb_name.upper())
                raise AssertionError(f"idempotent replay issued a mutating {verb_name} to {url}")

            return _mutate

        setattr(_Client, verb, _make_mutate(verb))

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    await effects.bindings.put(
        Binding(
            binding_id="discovery-source-binding",
            workspace_id="ws-1",
            project_id="project-1",
            node_id="node-1",
            capability="discovery.source",
            provider_name="discovery-source",
            config={"sources": [{"url": "https://feeds.example.com/rss", "category": "deals"}]},
        )
    )
    node = get_node(kind)(effect_context=effects)
    inputs = {"binding_id": "discovery-source-binding", "max_age_hours": 0}
    first = await node.run(inputs, _ctx(node_run_id="node-run-1"))
    second = await node.run(inputs, _ctx(node_run_id="node-run-retry-2"))
    assert first.success and second.success
    methods = seen["methods"]
    assert methods and all(method == "GET" for method in methods)
    assert second.output == first.output


@pytest.mark.asyncio
async def test_discovery_scout_replay_is_pure_and_stable() -> None:
    """The scout has no effect channel at all: replay is byte-identical."""
    kind = "discovery.scout"
    node = get_node(kind)()
    inputs = {
        "entries": [
            {
                "id": "t1",
                "url": "https://feeds.example.com/t",
                "title": "Tripod stand",
                "summary": "",
                "category": "deals",
                "source_url": "https://feeds.example.com/rss",
                "published_at": "",
            }
        ],
        "watch_topics": ["tripod"],
        "min_score": 0.1,
    }
    first = await node.run(inputs, _ctx(node_run_id="node-run-1"))
    second = await node.run(inputs, _ctx(node_run_id="node-run-retry-2"))
    assert first.success and second.success
    assert second.output == first.output


def test_every_idempotent_kind_has_a_conformance_case() -> None:
    """Declaring IDEMPOTENT is a promise; this is where the promise is kept.

    The case table above must cover every registered IDEMPOTENT kind. A new
    kind that declares the semantics without landing here fails this test --
    the catalog flag can no longer outrun the enforceable contract.
    """
    import maistro_design.explore  # noqa: F401  (the import is the registration)

    covered = {
        "dashboard.append_section",
        "design.explore",
        "fusion.test_run",
        "jira.poll",
        "airtable.poll",
        "jira.wait_for_subtasks",
        "discovery.source_fetch",
        "discovery.scout",
    }
    assert _idempotent_kinds() == covered, (
        "IDEMPOTENT declarations and conformance cases disagree; "
        "add or remove a case in test_idempotent_replay_conformance.py"
    )
