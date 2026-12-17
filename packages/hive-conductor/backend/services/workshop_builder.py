"""The worker that runs what the Workshop admits.

The Workshop admits a Builder Run and leaves it QUEUED. This cadence is what
executes it: it finds queued Runs the Workshop admitted, claims each one
(Run RUNNING, NodeRun RUNNING, a leased Attempt, all in one write), and runs
the Builder from ``maistro-core`` inside that Attempt.

Hive supplies only what is the product's to decide:

* the brief, from the backlog item the Run was admitted for, its sub-items,
  its linked Goal and the admitting user's preferences;
* the folder, one per Run under the data directory, so a later Attempt of the
  same Run carries on from the first one's revisions;
* a delegation grant for that Run, Attempt and folder, signed with the host's
  key and verified again before anything runs;
* the governed model client, bound to the Attempt by canonical execution.

It owns no lifecycle; canonical reconciliation folds the Attempt's outcome into
the Run. A Builder that finished completes it. A Builder that stopped before
finishing fails its Attempt, carrying its evidence, and the Run parks WAITING:
core's record that a retry decision is owed, which this worker does not take.
The folder and its revisions stay, so whoever decides to go on starts from them.

Builder Runs run in their own tasks, at most ``_MAX_CONCURRENT`` at a time, so
a long build never holds up the cadence or another Run. On shutdown a running
build is given ``_STOP_GRACE_S`` and then cancelled, which core records as a
requested cancellation.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from config import get_settings

from maistro.builders.builder_authority import issue_builder_grant, load_or_create_grant_key
from maistro.builders.builder_loop import BuilderBrief, BuilderLimits, BuilderTodo
from maistro.builders.builder_run import (
    WardenResultGuard,
    builder_attempt_result,
    run_builder_attempt,
)
from maistro.builders.grants import DelegationGrant, HmacGrantSignatureVerifier
from maistro.builders.vcs_git import GitVersionControl
from maistro.capabilities.model_chat import GovernedLLMClient
from maistro.graph.definitions import Graph, Node
from maistro.graph.nodes.base import NodeContext
from maistro.observability.correlation import bind_execution_context
from maistro.runs.consumer_claim import ConsumerClaimLost
from maistro.runs.execution import AttemptExecutionService
from maistro.runs.model import Run, RunStatus
from maistro.runs.sources import ADMISSION_SOURCE
from maistro.runs.store import run_cursor_key
from maistro.runtime import PythonExecutionRuntime
from services import backlog, goal_inspection, profile_store
from services import engine as engine_service
from services.dag_run_store import get_dag_run_store
from services.workspace_agent import resolve_workspace_agent

logger = logging.getLogger("hive.workshop_builder")

#: ``provenance[ADMISSION_SOURCE]`` of a Run the Workshop admitted for a Builder.
WORKSHOP_BUILDER_SOURCE = "workshop_builder"
#: Provenance key naming the backlog item a Builder Run was admitted for.
ITEM_ID_KEY = "item_id"
BUILDER_NODE_ID = "build"
BUILDER_NODE_TYPE = "builders.builder"

_EXECUTOR_ID = "workshop-builder"
_INTERVAL_S = 5.0
_PAGE = 50
_MAX_CONCURRENT = 2
_LEASE_TTL = timedelta(seconds=60)
_MAX_RUNTIME_S = 1800
_MAX_TOTAL_TOKENS = 2_000_000
_STOP_GRACE_S = 30.0
_RUNS_FOLDER = "builder-runs"
_KEYS_FOLDER = "keys"

_task: asyncio.Task[None] | None = None
_stopping: asyncio.Event | None = None
_running: dict[str, asyncio.Task[None]] = {}


class BuilderDidNotFinish(RuntimeError):
    """The Builder stopped before its goal was met. Carries its evidence."""

    def __init__(self, stop_reason: str, evidence: dict[str, Any]) -> None:
        super().__init__(f"the Builder stopped before finishing: {stop_reason}")
        self.attempt_evidence = evidence


@dataclass(frozen=True)
class _Host:
    """What the booted engine lends a Builder Run."""

    run_store: Any
    admitted_calls: Any
    warden: Any
    data_dir: Path


def builder_graph(
    *,
    workspace_id: str,
    project_id: str,
    name: str,
    item_id: str | None,
    issue_number: int,
    declared_surfaces: list[str],
) -> Graph:
    """The one-node Graph a Workshop Builder Run executes."""
    return Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name=name,
        nodes=[
            Node(
                node_id=BUILDER_NODE_ID,
                node_type=BUILDER_NODE_TYPE,
                name="Builder",
                parameters={
                    ITEM_ID_KEY: item_id,
                    "issue_number": issue_number,
                    "declared_surfaces": list(declared_surfaces),
                },
            )
        ],
    )


def builder_provenance(item_id: str | None) -> dict[str, Any]:
    """Provenance that marks a Run as this worker's to execute."""
    return {ADMISSION_SOURCE: WORKSHOP_BUILDER_SOURCE, ITEM_ID_KEY: item_id}


def _data_dir() -> Path:
    return Path(get_settings().conductor_data_dir).expanduser()


class _HostKeyVerifier:
    """Verifies against this host's signing key, read when a signature is checked.

    Reading it lazily means a grant rejected for any earlier reason (malformed,
    expired) never causes the key file to be created.
    """

    def verify(self, grant: DelegationGrant, digest: str) -> bool:
        key = load_or_create_grant_key(_data_dir() / _KEYS_FOLDER)
        return HmacGrantSignatureVerifier(key).verify(grant, digest)


def grant_verifier() -> _HostKeyVerifier:
    """The verifier for delegation grants this host issued."""
    return _HostKeyVerifier()


def _host() -> _Host | None:
    """The engine's authorities, or None when this process cannot run a Builder."""
    try:
        engine = engine_service.get_engine()
    except RuntimeError:
        return None
    run_store = getattr(engine, "run_store", None)
    bridge = getattr(engine, "_agent_port", None)
    admitted_calls = getattr(bridge, "admitted_calls", None)
    container = getattr(bridge, "container", None)
    if not callable(getattr(run_store, "claim_consumer_run", None)) or admitted_calls is None:
        return None
    return _Host(
        run_store=run_store,
        admitted_calls=admitted_calls,
        warden=getattr(container, "warden", None),
        data_dir=_data_dir(),
    )


async def tick_workshop_builder() -> int:
    """Start a task for each queued Builder Run there is room for. Returns how many."""
    host = _host()
    if host is None:
        return 0
    for run_id in [run_id for run_id, task in _running.items() if task.done()]:
        del _running[run_id]
    started = 0
    after = None
    while len(_running) < _MAX_CONCURRENT:
        queued = await host.run_store.list_by_status(
            RunStatus.QUEUED,
            limit=_PAGE,
            admission_source=WORKSHOP_BUILDER_SOURCE,
            after=after,
        )
        if not queued:
            break
        for run in queued:
            after = run_cursor_key(run)
            if run.run_id in _running or len(_running) >= _MAX_CONCURRENT:
                continue
            _running[run.run_id] = asyncio.create_task(
                _run_guarded(host, run), name=f"hive-workshop-builder:{run.run_id}"
            )
            started += 1
    return started


async def _run_guarded(host: _Host, run: Run) -> None:
    try:
        await execute_builder_run(host, run)
    except Exception:
        # The Attempt has already recorded the failure and the Run has been
        # terminalized from it; this is only so one Run cannot stop the cadence.
        logger.exception("workshop_builder run %s failed", run.run_id)


async def execute_builder_run(host: _Host, run: Run) -> None:
    """Claim one queued Builder Run and run it to a disposition."""
    nodes = run.graph.materialize().nodes
    if len(nodes) != 1 or nodes[0].node_type != BUILDER_NODE_TYPE:
        logger.warning("workshop_builder skipped %s: not a one-node Builder Run", run.run_id)
        return
    node = nodes[0]
    try:
        claim = await host.run_store.claim_consumer_run(
            run.run_id,
            node_id=node.node_id,
            runtime_id=PythonExecutionRuntime.__name__,
            executor_id=_EXECUTOR_ID,
            lease_ttl=_LEASE_TTL,
        )
    except ConsumerClaimLost:
        return  # another worker took it
    attempts = AttemptExecutionService(
        store=host.run_store, runtime=PythonExecutionRuntime(), lease_ttl=_LEASE_TTL
    )
    context = NodeContext(
        run_id=run.run_id,
        dag_id=run.graph.graph_id,
        node_id=node.node_id,
        user_id=run.accounting_principal_id,
        workspace_id=run.workspace_id,
        project_id=run.project_id,
    )
    inputs = dict(node.parameters)

    async def _build(_work_item: Any, attempt_context: Any) -> dict[str, Any]:
        return await _build_in_attempt(host, run, inputs, attempt_id=attempt_context.attempt_id)

    with bind_execution_context(run_id=run.run_id), contextlib.suppress(BuilderDidNotFinish):
        await attempts.execute_claimed(
            claim.attempt,
            inputs,
            context,
            executor=_build,
            timeout_s=float(_MAX_RUNTIME_S + 60),
            context_factory=_with_attempt_identity,
        )


def _with_attempt_identity(attempt: Any, context: Any) -> Any:
    return context.model_copy(
        update={"node_run_id": attempt.node_run_id, "attempt_id": attempt.attempt_id}
    )


async def _build_in_attempt(
    host: _Host, run: Run, inputs: dict[str, Any], *, attempt_id: str
) -> dict[str, Any]:
    root = host.data_dir / _RUNS_FOLDER / run.run_id
    key = load_or_create_grant_key(host.data_dir / _KEYS_FOLDER)
    grant = issue_builder_grant(
        key=key,
        run_id=run.run_id,
        attempt_id=attempt_id,
        root=root,
        worker_identity=_EXECUTOR_ID,
        max_runtime_s=_MAX_RUNTIME_S,
        max_total_tokens=_MAX_TOTAL_TOKENS,
    )
    llm = GovernedLLMClient(host.admitted_calls, workspace_id=run.workspace_id)
    projection = get_dag_run_store()
    reports: list[asyncio.Future[Any]] = []

    def report(message: str) -> None:
        # Sent as the Builder says it, not held until the end; awaited below so
        # every report is in the Workshop before the Attempt ends.
        reports.append(
            asyncio.ensure_future(
                projection.append_event(
                    run.run_id,
                    event_type="workshop.builder.report",
                    role="builder",
                    capability="builders.report",
                    payload={"message": message, "attempt_id": attempt_id},
                )
            )
        )

    def name_worker_calls(label: str) -> None:
        llm.set_agent_turn(agent_name=label, delegation_depth=1)

    attempt = await run_builder_attempt(
        brief=await _brief_for(run, inputs),
        grant=grant,
        verifier=HmacGrantSignatureVerifier(key),
        run_id=run.run_id,
        attempt_id=attempt_id,
        root=root,
        llm=llm,
        version_control=GitVersionControl(),
        guard=WardenResultGuard(host.warden) if host.warden is not None else None,
        limits=BuilderLimits(max_runtime_s=float(_MAX_RUNTIME_S)),
        on_report=report,
        on_worker_start=name_worker_calls,
    )
    await asyncio.gather(*reports, return_exceptions=True)
    recorded = builder_attempt_result(attempt)
    if not attempt.result.finished:
        raise BuilderDidNotFinish(attempt.result.stop_reason, recorded)
    return recorded


async def _brief_for(run: Run, inputs: dict[str, Any]) -> BuilderBrief:
    """What the Run's backlog item, Goal and admitting user say the work is."""
    actor = run.accounting_principal_id or ""
    agent = await resolve_workspace_agent(run.workspace_id)
    item_id = str(inputs.get(ITEM_ID_KEY) or "")
    if not item_id:
        name = run.graph.materialize().name
        return BuilderBrief(prompt=f"Work on Run {name}.", model=agent.model)
    detail = await backlog.get_detail(actor, item_id)
    item = detail["item"]
    prompt = "\n\n".join(
        part
        for part in (
            str(item["title"]),
            str(item.get("description") or ""),
            _labelled("Done means", item.get("acceptance_evidence")),
        )
        if part
    )
    return BuilderBrief(
        prompt=prompt,
        model=agent.model,
        goals=await _goals_for(actor, item, run.workspace_id),
        todos=tuple(
            BuilderTodo(todo_id=str(child["id"]), title=str(child["title"]))
            for child in detail["children"]
        ),
        preferences=_preferences_for(actor),
    )


def _labelled(label: str, value: Any) -> str:
    text = str(value or "").strip()
    return f"{label}: {text}" if text else ""


async def _goals_for(actor: str, item: dict[str, Any], workspace_id: str) -> tuple[str, ...]:
    goal_id = item.get("goal_id")
    if not goal_id:
        return ()
    view = await goal_inspection.goal_view(actor, str(goal_id), workspace_id=workspace_id)
    if view is None:
        return ()
    lines = [str(view.get("desired_state") or "").strip()]
    lines.extend(str(condition).strip() for condition in view.get("success_conditions") or ())
    return tuple(line for line in lines if line)


def _preferences_for(actor: str) -> str:
    preferences = profile_store.preferences(actor)
    return json.dumps(preferences, indent=2, sort_keys=True, default=str) if preferences else ""


async def _run(stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        try:
            await tick_workshop_builder()
        except Exception:
            # A store outage must not end the cadence; the next tick retries.
            logger.exception("workshop_builder_tick_failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=_INTERVAL_S)


def start_workshop_builder() -> None:
    """Start one process-local Builder cadence. Idempotent."""
    global _task, _stopping
    if _task is not None and not _task.done():
        return
    _stopping = asyncio.Event()
    _task = asyncio.create_task(_run(_stopping), name="hive-workshop-builder")


async def stop_workshop_builder() -> None:
    """Stop the cadence, then give running builds a grace period before cancelling them."""
    global _task, _stopping
    task, stopping = _task, _stopping
    _task = _stopping = None
    builds = list(_running.values())
    _running.clear()
    if stopping is not None:
        stopping.set()
    await _wind_down([task, *builds])


async def _wind_down(tasks: list[asyncio.Task[None] | None]) -> None:
    """Wait out the grace for this loop's unfinished tasks, then cancel the late ones."""
    loop = asyncio.get_running_loop()
    mine = [t for t in tasks if t is not None and not t.done() and t.get_loop() is loop]
    if not mine:
        return
    _done, late = await asyncio.wait(mine, timeout=_STOP_GRACE_S)
    for build in late:
        logger.warning("workshop_builder cancelling %s after the stop grace", build.get_name())
        build.cancel()
    await asyncio.gather(*late, return_exceptions=True)


__all__ = [
    "BUILDER_NODE_ID",
    "BUILDER_NODE_TYPE",
    "WORKSHOP_BUILDER_SOURCE",
    "BuilderDidNotFinish",
    "builder_graph",
    "builder_provenance",
    "execute_builder_run",
    "grant_verifier",
    "start_workshop_builder",
    "stop_workshop_builder",
    "tick_workshop_builder",
]
