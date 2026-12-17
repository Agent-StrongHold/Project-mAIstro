"""The worker that runs what the Workshop admits (`services.workshop_builder`).

Everything here is real except the model: the canonical run store with its
atomic claim, Attempt execution with its lease, the Workshop event bus, the
backlog, the signed grant, git, and Warden. The model is scripted.
"""

from __future__ import annotations

import asyncio
import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from routes.workshop_stream import (
    EmitWorkshopEventBody,
    PutAutoActionsBody,
    post_workshop_event,
    put_workshop_auto_actions,
)
from services import backlog as backlog_svc
from services import engine as engine_service
from services import workshop_builder
from services.dag_run_store import get_dag_run_store
from services.workshop_events import (
    WorkshopAutoAction,
    default_workshop_event_bus,
    reset_workshop_events_for_tests,
)
from services.workspace_authority import canonical_store_for_tests, create_workspace

from maistro.builders.builder_authority import (
    GRANT_KEY_FILENAME,
    issue_builder_grant,
    load_or_create_grant_key,
)
from maistro.builders.builder_run import BUILDER_EVIDENCE_KEY
from maistro.builders.grants import GrantRejectedError, validate_delegation_grant
from maistro.builders.named_ops import named_ops_from_metadata
from maistro.builders.vcs_git import GitVersionControl
from maistro.graph.definitions import Graph, Node
from maistro.identity import Principal
from maistro.observability.correlation import current_execution_context
from maistro.runs.consumer_claim import ClaimingInMemoryRunStore, ConsumerClaimLost
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.runs.scoped_reads import ScopedRunReader
from maistro.runs.sources import ADMISSION_SOURCE
from maistro.security.warden.detector import Warden

OWNER = "builder-owner"


class _Request:
    def __init__(self, user_id: str) -> None:
        self.state = SimpleNamespace(principal=Principal(user_id=user_id, username=user_id))


def say(text: str) -> dict[str, Any]:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    }


def call(name: str, **args: Any) -> dict[str, Any]:
    return calls((name, args))


def calls(*tool_calls: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call-{index}",
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)},
                        }
                        for index, (name, args) in enumerate(tool_calls)
                    ],
                }
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


class _Models:
    """Stands in for the governed model client; one instance is built per Attempt."""

    def __init__(self) -> None:
        self.script: list[Any] = []
        self.requests: list[dict[str, Any]] = []
        self.built_for: list[tuple[Any, str | None]] = []
        self.worker_turns: list[tuple[str, int]] = []
        self.gate: asyncio.Event | None = None

    def client(self, admitted_calls: Any, *, workspace_id: str | None = None) -> _Models:
        self.built_for.append((admitted_calls, workspace_id))
        return self

    def set_agent_turn(self, *, agent_name: str, delegation_depth: int) -> None:
        self.worker_turns.append((agent_name, delegation_depth))

    async def complete(
        self, messages: list[dict[str, Any]], model: str, **options: Any
    ) -> dict[str, Any]:
        bound = current_execution_context()
        self.requests.append(
            {
                "messages": [dict(message) for message in messages],
                "model": model,
                "bound": (bound.run_id, bound.node_run_id, bound.attempt_id),
            }
        )
        if self.gate is not None:
            await self.gate.wait()
        return self.script.pop(0) if self.script else say("still thinking")


@pytest.fixture(autouse=True)
def _clean() -> Any:
    reset_workshop_events_for_tests()
    workshop_builder._running.clear()
    yield
    reset_workshop_events_for_tests()
    workshop_builder._running.clear()


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "data"
    monkeypatch.setattr(
        workshop_builder, "get_settings", lambda: SimpleNamespace(conductor_data_dir=str(path))
    )
    return path


@pytest.fixture
def models(monkeypatch: pytest.MonkeyPatch) -> _Models:
    fake = _Models()
    monkeypatch.setattr(workshop_builder, "GovernedLLMClient", fake.client)
    return fake


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, data_dir: Path) -> ClaimingInMemoryRunStore:
    ws_store = canonical_store_for_tests()
    run_store = ClaimingInMemoryRunStore(project_store=ws_store.project_store)
    bridge = SimpleNamespace(
        admitted_calls="admitted-calls", container=SimpleNamespace(warden=Warden())
    )
    engine = SimpleNamespace(
        run_store=run_store,
        run_reader=ScopedRunReader(run_store, ws_store, ws_store.project_store),
        _agent_port=bridge,
    )
    monkeypatch.setattr(engine_service, "get_engine", lambda: engine)
    return run_store


async def _workspace() -> str:
    ws = await create_workspace(
        creator_user_id=OWNER,
        name="Builder Workspace",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    await put_workshop_auto_actions(
        str(ws.id),
        PutAutoActionsBody(
            auto_actions=[
                WorkshopAutoAction(
                    rule_id="in-progress-builds",
                    trigger="backlog_status_changed",
                    enabled=True,
                    target_column="in_progress",
                    action="spawn_builders_dag",
                    dag_template="builders-verify-and-revise",
                    pack_id="engineering",
                )
            ]
        ),
        _Request(OWNER),  # type: ignore[arg-type]
    )
    return str(ws.id)


async def _admit(ws_id: str, item_id: str, *, issue_number: int = 7) -> str:
    spawned = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(
            trigger="backlog_status_changed",
            item_id=item_id,
            source_column="todo",
            target_column="in_progress",
            issue_number=issue_number,
        ),
        _Request(OWNER),  # type: ignore[arg-type]
    )
    assert spawned["action_taken"] == "spawn_builders_dag", spawned
    return str(spawned["run_id"])


async def _item(ws_id: str, title: str = "Add a greeting module", **fields: Any) -> Any:
    return await backlog_svc.create_item(OWNER, title=title, workspace_id=ws_id, **fields)


async def _finish_builds() -> None:
    await asyncio.gather(*workshop_builder._running.values())


async def _only_attempt(store: ClaimingInMemoryRunStore, run_id: str) -> Any:
    (node_run,) = await store.list_node_runs(run_id)
    (attempt,) = await store.list_attempts(node_run.node_run_id)
    return attempt


# -- the whole path ----------------------------------------------------------


async def test_an_admitted_workshop_run_is_claimed_built_and_completed(
    store: ClaimingInMemoryRunStore, models: _Models, data_dir: Path
) -> None:
    ws_id = await _workspace()
    item = await _item(
        ws_id,
        description="A module with one greet() function.",
        acceptance_evidence="greet() returns 'hi'",
    )
    (child,) = await backlog_svc.decompose_item(
        OWNER, item.id, expected_version=item.version, children=[{"title": "Write greet.py"}]
    )
    run_id = await _admit(ws_id, item.id)

    admitted = await store.get_run(run_id)
    assert admitted is not None
    assert admitted.status is RunStatus.QUEUED
    assert admitted.provenance[ADMISSION_SOURCE] == "workshop_builder"
    (node,) = admitted.graph.materialize().nodes
    assert (node.node_id, node.node_type) == ("build", "builders.builder")
    assert node.parameters["item_id"] == item.id

    models.script = [
        call("write_file", path="greet.py", content="def greet():\n    return 'hi'\n"),
        calls(("commit", {"message": "Add greet"}), ("complete_todo", {"todo_id": child.id})),
        call("report", message="The greeting module is in."),
        call("finish", summary="Added greet.py."),
    ]

    assert await workshop_builder.tick_workshop_builder() == 1
    assert await workshop_builder.tick_workshop_builder() == 0
    await _finish_builds()

    done = await store.get_run(run_id)
    assert done is not None
    assert done.status is RunStatus.COMPLETED

    attempt = await _only_attempt(store, run_id)
    assert attempt.status is AttemptStatus.COMPLETED
    assert attempt.result["output"]["finished"] is True
    assert attempt.result["output"]["summary"] == "Added greet.py."
    assert attempt.result["output"]["todos"] == [
        {"todo_id": child.id, "title": "Write greet.py", "done": True}
    ]
    evidence = attempt.result["metadata"][BUILDER_EVIDENCE_KEY]
    assert evidence["grant_id"] == f"builder:{attempt.attempt_id}"
    assert evidence["grant_digest"].startswith("sha256:")
    executed = [
        op["payload"]["tool"]
        for op in named_ops_from_metadata(attempt.result["metadata"])
        if op["op"] == "tool.execute"
    ]
    assert executed == ["write_file", "commit", "complete_todo", "report", "finish"]

    folder = data_dir / "builder-runs" / run_id
    assert (folder / "greet.py").read_text() == "def greet():\n    return 'hi'\n"
    assert [r.summary for r in GitVersionControl().open(folder).log()] == ["Add greet"]
    key_file = data_dir / "keys" / GRANT_KEY_FILENAME
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600

    # The model was the governed client for this Workspace, called inside the
    # canonical Attempt every time.
    assert models.built_for == [("admitted-calls", ws_id)]
    assert {request["bound"] for request in models.requests} == {
        (run_id, attempt.node_run_id, attempt.attempt_id)
    }
    brief = models.requests[0]["messages"][1]["content"]
    assert "Add a greeting module" in brief
    assert "A module with one greet() function." in brief
    assert "Done means: greet() returns 'hi'" in brief
    assert f"- [ ] {child.id}: Write greet.py" in brief

    events = get_dag_run_store().get_run(run_id)["events"]  # type: ignore[index]
    reports = [event for event in events if event["event_type"] == "workshop.builder.report"]
    assert [report["payload"]["message"] for report in reports] == ["The greeting module is in."]

    assert await workshop_builder.tick_workshop_builder() == 0


async def test_a_builder_that_stops_early_fails_its_attempt_and_keeps_its_evidence(
    store: ClaimingInMemoryRunStore, models: _Models
) -> None:
    ws_id = await _workspace()
    item = await _item(ws_id)
    run_id = await _admit(ws_id, item.id)
    # The same call over and over: the Builder gives up rather than loop.
    models.script = [call("read_file", path="missing.txt") for _ in range(8)]

    await workshop_builder.tick_workshop_builder()
    await _finish_builds()

    attempt = await _only_attempt(store, run_id)
    assert attempt.status is AttemptStatus.FAILED
    assert "the Builder stopped before finishing" in (attempt.error or "")
    assert attempt.result["output"]["finished"] is False
    assert attempt.result["output"]["stop_reason"]
    assert attempt.result["metadata"][BUILDER_EVIDENCE_KEY]["grant_id"]
    # Core's rule for a failed Attempt: the Run parks, owing a retry decision.
    # The worker does not take that decision, and does not pick the Run up again.
    parked = await store.get_run(run_id)
    assert parked is not None
    assert parked.status is RunStatus.WAITING
    assert await workshop_builder.tick_workshop_builder() == 0


# -- the brief ---------------------------------------------------------------


async def test_the_brief_carries_the_goal_and_the_admitting_users_preferences(
    store: ClaimingInMemoryRunStore, models: _Models, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, str, str | None]] = []

    async def goal_view(user_id: str, goal_id: str, *, workspace_id: str | None = None) -> Any:
        asked.append((user_id, goal_id, workspace_id))
        return {
            "desired_state": "Visitors are greeted.",
            "success_conditions": ["greet() exists", "  "],
        }

    monkeypatch.setattr(workshop_builder.goal_inspection, "goal_view", goal_view)
    monkeypatch.setattr(
        workshop_builder.profile_store,
        "preferences",
        lambda user_id: {"tone": "brief"} if user_id == OWNER else {},
    )
    ws_id = await _workspace()
    item = await _item(ws_id, goal_id="goal-1")
    await _admit(ws_id, item.id)
    models.script = [call("finish", summary="Nothing to do.")]

    await workshop_builder.tick_workshop_builder()
    await _finish_builds()

    assert asked == [(OWNER, "goal-1", ws_id)]
    brief = models.requests[0]["messages"][1]["content"]
    assert "Visitors are greeted." in brief
    assert "greet() exists" in brief
    assert '"tone": "brief"' in brief


async def test_a_goal_the_admitting_user_cannot_see_adds_nothing_to_the_brief(
    store: ClaimingInMemoryRunStore, models: _Models, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def goal_view(user_id: str, goal_id: str, *, workspace_id: str | None = None) -> Any:
        return None

    monkeypatch.setattr(workshop_builder.goal_inspection, "goal_view", goal_view)
    ws_id = await _workspace()
    item = await _item(ws_id, goal_id="someone-elses-goal")
    run_id = await _admit(ws_id, item.id)
    models.script = [call("finish", summary="Done.")]

    await workshop_builder.tick_workshop_builder()
    await _finish_builds()

    assert (await _only_attempt(store, run_id)).status is AttemptStatus.COMPLETED
    assert "someone-elses-goal" not in models.requests[0]["messages"][1]["content"]


async def test_a_run_admitted_without_a_backlog_item_is_briefed_by_its_name(
    store: ClaimingInMemoryRunStore, models: _Models
) -> None:
    ws_id = await _workspace()
    spawned = await post_workshop_event(
        ws_id,
        EmitWorkshopEventBody(
            trigger="backlog_status_changed",
            source_column="todo",
            target_column="in_progress",
            issue_number=3,
        ),
        _Request(OWNER),  # type: ignore[arg-type]
    )
    run_id = str(spawned["run_id"])
    admitted = await store.get_run(run_id)
    assert admitted is not None
    # Reported and finished in one step: the report is still on its way to the
    # Workshop when the Builder returns, and must be there before the Attempt ends.
    models.script = [calls(("report", {"message": "All done."}), ("finish", {"summary": "Done."}))]

    await workshop_builder.tick_workshop_builder()
    await _finish_builds()

    assert (await _only_attempt(store, run_id)).status is AttemptStatus.COMPLETED
    events = get_dag_run_store().get_run(run_id)["events"]  # type: ignore[index]
    assert [e["payload"]["message"] for e in events if e["capability"] == "builders.report"] == [
        "All done."
    ]
    name = admitted.graph.materialize().name
    assert f"Work on Run {name}." in models.requests[0]["messages"][1]["content"]


async def test_a_subagents_model_calls_are_named_for_it_and_no_warden_means_no_guard(
    store: ClaimingInMemoryRunStore, models: _Models, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = engine_service.get_engine()
    monkeypatch.setattr(engine._agent_port, "container", None)
    ws_id = await _workspace()
    item = await _item(ws_id)
    run_id = await _admit(ws_id, item.id)
    models.script = [
        call("spawn_subagent", prompt="Look around."),
        say("Nothing here yet."),
        call("finish", summary="Looked."),
    ]

    await workshop_builder.tick_workshop_builder()
    await _finish_builds()

    assert models.worker_turns == [("subagent#1", 1)]
    assert (await _only_attempt(store, run_id)).status is AttemptStatus.COMPLETED


# -- what the cadence takes and leaves ----------------------------------------


async def test_only_two_builds_run_at_once_and_the_rest_wait_their_turn(
    store: ClaimingInMemoryRunStore, models: _Models
) -> None:
    ws_id = await _workspace()
    run_ids = [await _admit(ws_id, (await _item(ws_id, f"Item {n}")).id) for n in range(3)]
    models.gate = asyncio.Event()
    models.script = [call("finish", summary="Done.") for _ in run_ids]

    assert await workshop_builder.tick_workshop_builder() == 2
    await asyncio.sleep(0.05)
    assert await workshop_builder.tick_workshop_builder() == 0
    statuses = [(await store.get_run(run_id)).status for run_id in run_ids]  # type: ignore[union-attr]
    assert sorted(status.value for status in statuses) == ["queued", "running", "running"]

    models.gate.set()
    await _finish_builds()
    assert await workshop_builder.tick_workshop_builder() == 1
    await _finish_builds()
    for run_id in run_ids:
        assert (await store.get_run(run_id)).status is RunStatus.COMPLETED  # type: ignore[union-attr]


async def test_a_run_another_worker_claimed_first_is_left_to_it(
    store: ClaimingInMemoryRunStore, models: _Models, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_id = await _workspace()
    run_id = await _admit(ws_id, (await _item(ws_id)).id)

    async def lost(*args: Any, **kwargs: Any) -> Any:
        raise ConsumerClaimLost("taken")

    monkeypatch.setattr(store, "claim_consumer_run", lost)

    assert await workshop_builder.tick_workshop_builder() == 1
    await _finish_builds()

    assert models.requests == []
    assert await store.list_node_runs(run_id) == []


async def test_a_run_that_is_not_one_builder_node_is_not_executed(
    store: ClaimingInMemoryRunStore, models: _Models
) -> None:
    ws_id = await _workspace()
    admitted = await store.get_run(await _admit(ws_id, (await _item(ws_id)).id))
    assert admitted is not None
    graph = Graph(
        workspace_id=admitted.workspace_id,
        project_id=admitted.project_id,
        name="not a Builder",
        nodes=[Node(node_id="other", node_type="builders.pipeline_stage", name="Other")],
    )
    other = await store.create_run(
        graph, actor_principal_id=OWNER, provenance=workshop_builder.builder_provenance(None)
    )
    host = workshop_builder._host()
    assert host is not None

    await workshop_builder.execute_builder_run(host, other)

    assert models.requests == []
    assert await store.list_node_runs(other.run_id) == []


async def test_nothing_runs_without_an_engine_that_can_claim_and_call_models(
    store: ClaimingInMemoryRunStore, models: _Models, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_id = await _workspace()
    await _admit(ws_id, (await _item(ws_id)).id)
    engine = engine_service.get_engine()

    monkeypatch.setattr(engine._agent_port, "admitted_calls", None)
    assert await workshop_builder.tick_workshop_builder() == 0

    monkeypatch.setattr(
        engine_service, "get_engine", lambda: SimpleNamespace(run_store=object(), _agent_port=None)
    )
    assert await workshop_builder.tick_workshop_builder() == 0

    def not_started() -> Any:
        raise RuntimeError("engine not started")

    monkeypatch.setattr(engine_service, "get_engine", not_started)
    assert await workshop_builder.tick_workshop_builder() == 0
    assert workshop_builder._running == {}


async def test_one_run_blowing_up_does_not_reach_the_cadence(
    store: ClaimingInMemoryRunStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_id = await _workspace()
    await _admit(ws_id, (await _item(ws_id)).id)

    async def explode(host: Any, run: Any) -> None:
        raise OSError("the disk went away")

    monkeypatch.setattr(workshop_builder, "execute_builder_run", explode)

    assert await workshop_builder.tick_workshop_builder() == 1
    await _finish_builds()  # would raise here if the failure escaped the task


# -- the host's grant key -----------------------------------------------------


def test_the_host_verifier_accepts_only_grants_this_host_signed(data_dir: Path) -> None:
    now = datetime.now(UTC)
    fields = {
        "run_id": "run-1",
        "attempt_id": "attempt-1",
        "root": data_dir / "builder-runs" / "run-1",
        "worker_identity": "workshop-builder",
        "max_runtime_s": 60,
        "max_total_tokens": 1000,
        "now": now,
    }
    verifier = workshop_builder.grant_verifier()
    assert not (data_dir / "keys").exists()  # nothing is created until a signature is checked

    ours = issue_builder_grant(key=load_or_create_grant_key(data_dir / "keys"), **fields)
    validate_delegation_grant(ours, now=now, signature_verifier=verifier)

    theirs = issue_builder_grant(key=b"k" * 32, **fields)
    with pytest.raises(GrantRejectedError, match="signature"):
        validate_delegation_grant(
            theirs, now=now + timedelta(seconds=1), signature_verifier=verifier
        )


# -- starting and stopping ----------------------------------------------------


async def test_the_cadence_starts_once_survives_a_failing_tick_and_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticks: list[int] = []

    async def tick() -> int:
        ticks.append(len(ticks))
        if len(ticks) == 1:
            raise OSError("the store is down")
        return 0

    monkeypatch.setattr(workshop_builder, "tick_workshop_builder", tick)
    monkeypatch.setattr(workshop_builder, "_INTERVAL_S", 0.01)

    workshop_builder.start_workshop_builder()
    cadence = workshop_builder._task
    workshop_builder.start_workshop_builder()
    assert workshop_builder._task is cadence

    while len(ticks) < 3:
        await asyncio.sleep(0.01)
    await workshop_builder.stop_workshop_builder()

    assert cadence is not None and cadence.done() and not cadence.cancelled()
    assert workshop_builder._task is None
    await workshop_builder.stop_workshop_builder()  # nothing left to stop


async def test_stopping_cancels_a_build_that_outlasts_the_grace(
    store: ClaimingInMemoryRunStore, models: _Models, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workshop_builder, "_STOP_GRACE_S", 0.05)
    ws_id = await _workspace()
    run_id = await _admit(ws_id, (await _item(ws_id)).id)
    models.gate = asyncio.Event()  # never set: the model call never returns

    await workshop_builder.tick_workshop_builder()
    await asyncio.sleep(0.05)
    (build,) = workshop_builder._running.values()

    await workshop_builder.stop_workshop_builder()

    assert build.done()
    assert workshop_builder._running == {}
    attempt = await _only_attempt(store, run_id)
    assert attempt.status is AttemptStatus.CANCELLED
    # A stop that was asked for is a decision already taken: the Run is
    # cancelled, not left parked as if a retry were owed.
    cancelled = await store.get_run(run_id)
    assert cancelled is not None
    assert cancelled.status is RunStatus.CANCELLED


async def test_a_workshop_event_acts_only_on_a_grant_this_host_signed(
    store: ClaimingInMemoryRunStore, data_dir: Path
) -> None:
    ws_id = await _workspace()
    now = datetime.now(UTC)
    fields = {
        "run_id": "run-1",
        "attempt_id": "attempt-1",
        "root": data_dir / "builder-runs" / "run-1",
        "worker_identity": "workshop-builder",
        "max_runtime_s": 600,
        "max_total_tokens": 1000,
        "now": now,
    }

    async def emit(grant: Any) -> Any:
        return await default_workshop_event_bus.emit(
            ws_id,
            trigger="backlog_status_changed",
            actor=OWNER,
            source_column="todo",
            target_column="in_progress",
            delegation_grant=grant,
        )

    ours = issue_builder_grant(key=load_or_create_grant_key(data_dir / "keys"), **fields)
    assert (await emit(ours)).action_taken == "spawn_builders_dag"

    theirs = issue_builder_grant(key=b"k" * 32, **fields)
    refused = await emit(theirs)
    assert refused.action_taken == "grant_denied"
    assert "signature" in refused.gate_event["reason"]

    unsigned = ours.model_copy(update={"signature": None})
    assert (await emit(unsigned)).action_taken == "grant_denied"
