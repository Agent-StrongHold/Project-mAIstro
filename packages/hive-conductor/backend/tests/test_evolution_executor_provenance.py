"""#51: the Evolve Run's durable-execution marker survives restart and inspection.

The acceptance contract has two halves that the admission-time assertion in
``test_evolution_canonical_graph.py`` cannot reach on its own:

* "survives restart" -- ``executor: "durable_graph"`` is stamped once, at
  admission, on the in-process ``DurableRunRecord``. A consumer that only ever
  sees the object the admitter returned proves nothing about the durable row.
  These legs read the marker back off the persisted Run: first from a second
  store object over the same durable file (the shape every restart leg in this
  lane uses), then from the genuinely distinct OS process the #1064 close bar
  already launches, and finally from a Run the shipped recovery seam resumed.
* "is identical through #1036 observations" -- Conductor's single authorization
  door (``services.dag_run_inspection``) is what an audit or history consumer
  actually holds, and it answers from the canonical Run rather than from any
  projection row Evolve never wrote. A marker nobody downstream can read would
  satisfy the letter of the AC and none of its purpose.

Nothing here mocks admission: the Runs are produced by the shipped
``run_canonical_evolution_cycle`` over real durable stores, and every assertion
is made against a Run re-read through a production read path.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from test_evolution_restart_replay import (  # noqa: E402
    _ACTOR,
    _WS,
    _config,
    _KillingDomainStore,
    _ProcessKilled,
    _ReplayCycle,
    _restore_process,
    _seed_population,
    _Spine,
)

pytestmark = pytest.mark.contract("behavioral")

_MARKER = "durable_graph"


@pytest.fixture
def cycle_double(monkeypatch: pytest.MonkeyPatch) -> _ReplayCycle:
    """The deterministic finalize double, shared by every leg of one test."""
    import maistro_evolve.cycle as cycle_module

    double = _ReplayCycle()

    def _factory(**kwargs: Any) -> _ReplayCycle:
        double.harness = kwargs.get("harness")
        double.tournament = kwargs.get("tournament")
        double.archive = kwargs.get("archive")
        double._child_bred = False
        double._improved = False
        double._cycle_count = 0
        double.at_finalize_population = None
        double.at_finalize_tournament = None
        return double

    monkeypatch.setattr(cycle_module, "EvolutionCycle", _factory)
    return double


@pytest.fixture
def compressed_leases(monkeypatch: pytest.MonkeyPatch) -> None:
    """Advance recovery's wall-clock read past the killed walker's Attempt TTL.

    Live walkers keep the real ``GRAPH_ATTEMPT_LEASE_TTL`` so the monotonic
    heartbeat deadline (#2678) never cancels healthy execution; only the
    reconciliation clock in ``attempt_executor`` reads past the TTL, modeling
    a restart after the lease expires without sleeping.
    """
    from maistro.graph.durable_runs import attempt_executor

    class _PostTtlDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return (
                datetime.now(tz) + attempt_executor.GRAPH_ATTEMPT_LEASE_TTL + timedelta(seconds=1)
            )

    monkeypatch.setattr(attempt_executor, "datetime", _PostTtlDatetime)


async def _admit_and_complete(spine: _Spine, *, cycle_number: int = 1) -> str:
    """One healthy shipped cycle over `spine`; return its canonical Run id."""
    from services.evolution_graph import run_canonical_evolution_cycle

    from maistro.runs.model import RunStatus
    from maistro_evolve.tournament import EloTournament

    population = _seed_population()
    tournament = EloTournament()
    record = await run_canonical_evolution_cycle(
        population=population,
        tournament=tournament,
        config=_config(),
        harness=SimpleNamespace(fidelity="proxy"),
        llm_call=None,
        actor_principal_id=_ACTOR,
        cycle_number=cycle_number,
        container=spine.container(),
        domain_store=spine.domain_store,
    )
    assert record.run.status is RunStatus.COMPLETED
    return record.run_id


@pytest.mark.asyncio
async def test_executor_marker_survives_a_restarted_process(
    tmp_path: Path,
    cycle_double: _ReplayCycle,
) -> None:
    """A second store object over the same durable file reads the same marker.

    The admission assertion alone would pass even if ``create_run`` dropped the
    provenance column on write, because it checks the object the admitter
    handed back. This leg closes that gap: the writer's connection is closed, a
    fresh spine opens the same sqlite file, and the marker is read off the
    reloaded Run.
    """
    from maistro.runs.model import RunStatus

    spine = await _Spine(tmp_path, _WS).start()
    await spine.project_store.create_root(_WS)
    run_id = await _admit_and_complete(spine)
    admitted = await spine.run_store.get_run(run_id)
    assert admitted is not None
    admitted_provenance = dict(admitted.provenance)
    assert admitted_provenance["executor"] == _MARKER

    await spine.close()

    restarted = await _Spine(tmp_path, _WS).start()
    reloaded = await restarted.run_store.get_run(run_id)
    assert reloaded is not None
    assert reloaded.status is RunStatus.COMPLETED
    # The whole admission provenance survives, not just the marker: a consumer
    # that re-reads the Run after a restart sees the identical audit record.
    assert dict(reloaded.provenance) == admitted_provenance
    assert reloaded.provenance["executor"] == _MARKER
    # And the marker is what the recovery seam's own eligibility test reads,
    # so a restarted process still knows which adapter owns this Run.
    from services.evolution_graph import _admitted_by_evolve

    assert _admitted_by_evolve(reloaded)
    await restarted.close()


@pytest.mark.asyncio
async def test_executor_marker_identical_through_recovered_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cycle_double: _ReplayCycle,
    compressed_leases: None,
) -> None:
    """Recovery resumes the exact Run without rewriting its execution owner.

    The killed walker is the #1064 worst window (durable battle row committed,
    process gone before the Attempt terminal). Recovery runs on a fresh spine
    over the same durable files; the Run it terminalizes must carry the marker
    admission stamped, byte-identical -- not a marker the resumed executor
    re-derived, backfilled, or silently dropped.
    """
    from services.evolution_graph import _admitted_by_evolve, _recovery_resolver

    from maistro.graph.durable_runs import resume_due_graph_runs
    from maistro.runs.model import RunStatus
    from maistro_evolve.tournament import EloTournament

    spine = await _Spine(tmp_path, _WS).start()
    await spine.project_store.create_root(_WS)
    population = _seed_population()
    tournament = EloTournament()
    killing = _KillingDomainStore(spine.domain_store, kill_after_inserts=2)
    with pytest.raises(_ProcessKilled):
        from services.evolution_graph import run_canonical_evolution_cycle

        await run_canonical_evolution_cycle(
            population=population,
            tournament=tournament,
            config=_config(),
            harness=SimpleNamespace(fidelity="proxy"),
            llm_call=None,
            actor_principal_id=_ACTOR,
            cycle_number=1,
            container=spine.container(),
            domain_store=killing,
        )
    journaled = await spine.domain_store.list_battle_publications(_WS)
    assert len(journaled) == 2
    run_id = journaled[0].run_id
    stranded = await spine.run_store.get_run(run_id)
    assert stranded is not None
    stranded_provenance = dict(stranded.provenance)
    assert stranded_provenance["executor"] == _MARKER
    assert stranded.status is not RunStatus.COMPLETED
    await spine.close()

    recovered = await _Spine(tmp_path, _WS).start()
    await _restore_process(recovered, monkeypatch)
    resumed = await resume_due_graph_runs(
        store=recovered.graph_run_store,
        run_store=recovered.run_store,
        node_resolver_factory=_recovery_resolver,
        eligible=_admitted_by_evolve,
        limit=5,
        now=datetime.now(UTC) + timedelta(hours=2),
    )
    assert resumed == 1

    final = await recovered.run_store.get_run(run_id)
    assert final is not None
    assert final.status is RunStatus.COMPLETED
    assert dict(final.provenance) == stranded_provenance
    assert final.provenance["executor"] == _MARKER
    await recovered.close()


#: Driver for the genuinely distinct OS process. It reports the marker it read
#: off the recovered Run -- straight from the durable row, in a fresh
#: interpreter -- plus the same Run facts the #1064 leg already compares.
_CHILD_DRIVER = r"""
import asyncio
import json
import os
import pathlib
import sys
from datetime import UTC, datetime, timedelta

workspace, run_id = sys.argv[1], sys.argv[2]

import maistro.graph.durable_runs.attempt_executor as attempt_executor


class _PostTtlDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + attempt_executor.GRAPH_ATTEMPT_LEASE_TTL + timedelta(seconds=1)


attempt_executor.datetime = _PostTtlDatetime

import test_evolution_restart_replay as replay  # noqa: E402  (inserts the tests dir)


async def main() -> int:
    import pytest

    import maistro_evolve.cycle as cycle_module
    from maistro.graph.durable_runs import resume_due_graph_runs
    from services.evolution_graph import _admitted_by_evolve, _recovery_resolver

    double = replay._ReplayCycle()

    def _factory(**kwargs: object) -> replay._ReplayCycle:
        double.harness = kwargs.get("harness")
        double.tournament = kwargs.get("tournament")
        double.archive = kwargs.get("archive")
        double._child_bred = False
        double._improved = False
        double._cycle_count = 0
        double.at_finalize_population = None
        double.at_finalize_tournament = None
        return double

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(cycle_module, "EvolutionCycle", _factory)

    spine = await replay._Spine(pathlib.Path(os.environ["MAISTRO_REPLAY_DIR"]), workspace).start()
    try:
        await replay._restore_process(spine, monkeypatch)
        resumed = await resume_due_graph_runs(
            store=spine.graph_run_store,
            run_store=spine.run_store,
            node_resolver_factory=_recovery_resolver,
            eligible=_admitted_by_evolve,
            limit=5,
            now=datetime.now(UTC) + timedelta(hours=2),
        )
        run = await spine.run_store.get_run(run_id)
        if run is None:
            print(json.dumps({"error": "run not found"}))
            return 3
        print(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "resumed": resumed,
                    "status": str(run.status),
                    "provenance": dict(run.provenance),
                }
            )
        )
        return 0
    finally:
        await spine.close()


raise SystemExit(asyncio.run(main()))
"""


@pytest.mark.asyncio
async def test_executor_marker_identical_in_a_distinct_os_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cycle_double: _ReplayCycle,
    compressed_leases: None,
) -> None:
    """A fresh interpreter reads the same marker the admitter wrote (#51, #1064).

    In-process restart legs still share the interpreter's module state. This
    leg hands the recovery to a child process that receives nothing but the
    workspace id, the Run id, and the durable directory: the marker it reports
    is the persisted column, read by code that never saw the admission.
    """
    workspace = f"{_WS}-{uuid.uuid4().hex[:10]}"
    spine = await _Spine(tmp_path, workspace).start()
    await spine.project_store.create_root(workspace)
    population = _seed_population()
    from maistro_evolve.tournament import EloTournament

    tournament = EloTournament()
    killing = _KillingDomainStore(spine.domain_store, kill_after_inserts=2)
    from services.evolution_graph import run_canonical_evolution_cycle

    with pytest.raises(_ProcessKilled):
        await run_canonical_evolution_cycle(
            population=population,
            tournament=tournament,
            config=_config(),
            harness=SimpleNamespace(fidelity="proxy"),
            llm_call=None,
            actor_principal_id=_ACTOR,
            cycle_number=1,
            container=spine.container(),
            domain_store=killing,
        )
    journaled = await spine.domain_store.list_battle_publications(workspace)
    run_id = journaled[0].run_id
    admitted = await spine.run_store.get_run(run_id)
    assert admitted is not None
    admitted_provenance = dict(admitted.provenance)
    assert admitted_provenance["executor"] == _MARKER
    await spine.close()

    # The child opens its own sqlite spine over the same durable directory.
    # ``_Spine`` derives both file names from that directory, so passing it
    # through the environment is enough to point the child at the parent's rows.
    backend_dir = Path(__file__).resolve().parents[1]
    child_env = dict(os.environ)
    # The child leg is durable-file restart: a stray server DSN would send its
    # stores somewhere else entirely, so none is forwarded.
    for key in ("MAISTRO_TEST_PG_DSN", "DATABASE_URL", "POSTGRES_DSN", "POSTGRES_URL"):
        child_env.pop(key, None)
    child_env.update(
        {
            "MAISTRO_REPLAY_DIR": str(tmp_path),
            "PYTHONPATH": os.pathsep.join(
                [str(backend_dir), str(_TESTS)] + [entry for entry in sys.path if entry]
            ),
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD_DRIVER, workspace, run_id],
        env=child_env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, (
        f"child inspection process failed rc={proc.returncode}\n"
        f"stdout={proc.stdout}\nstderr={proc.stderr[-4000:]}"
    )
    from maistro.runs.model import RunStatus

    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["pid"] != os.getpid(), "recovery must run in another OS process"
    assert result["resumed"] == 1
    assert result["status"] == str(RunStatus.COMPLETED), result
    # Byte-identical: the distinct process reads exactly the audit record
    # admission wrote, with no re-derivation and no lost marker.
    assert result["provenance"] == admitted_provenance
    assert result["provenance"]["executor"] == _MARKER


@pytest.mark.asyncio
async def test_executor_marker_reaches_the_conductor_inspection_door(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    cycle_double: _ReplayCycle,
) -> None:
    """The #1036 door is the observation channel, and it carries the marker.

    Evolve writes no Conductor projection row, so an audit consumer's only
    route to one of its Runs is the scoped canonical read
    (``canonical_runs_for``) behind the inspection door. This leg runs the
    shipped cycle into a real durable spine inside a real canonical Workspace,
    then asks the door -- not the store -- what produced that Run.
    """
    from services.dag_run_inspection import canonical_runs_for, visible_run_detail
    from services.evolution_graph import run_canonical_evolution_cycle
    from services.evolve_domain_store import SqliteEvolveDomainStore
    from services.workspace_authority import canonical_store_for_tests, create_workspace

    from maistro.graph.durable_runs import CanonicalDurableRunStore
    from maistro.runs.model import RunStatus
    from maistro.runs.scoped_reads import ScopedRunReader
    from maistro.runs.wiring import wire_execution_spine
    from maistro_evolve.tournament import EloTournament

    user = f"evolve-audit-{uuid.uuid4().hex[:8]}"
    view = await create_workspace(
        creator_user_id=user,
        name="Evolve audit recert",
        persona_template_id="pm_fleet",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    import aiosqlite

    conn = await aiosqlite.connect(tmp_path / "spine.db")
    (
        project_store,
        run_store,
        _admitter,
        _templates,
        _schedules,
        continuation,
    ) = await wire_execution_spine(conn, workspace_id=view.id)
    spine = SimpleNamespace(
        config=SimpleNamespace(workspace_id=view.id),
        project_scope_store=project_store,
        run_store=run_store,
        graph_run_store=CanonicalDurableRunStore(run_store, continuation),
    )
    domain_store = SqliteEvolveDomainStore(str(tmp_path / "evolve_domain.db"))
    await domain_store.ensure_schema()

    population = _seed_population()
    tournament = EloTournament()
    record = await run_canonical_evolution_cycle(
        population=population,
        tournament=tournament,
        config=_config(),
        harness=SimpleNamespace(fidelity="proxy"),
        llm_call=None,
        actor_principal_id=user,
        cycle_number=1,
        container=spine,
        domain_store=domain_store,
    )
    assert record.run.status is RunStatus.COMPLETED
    admitted = await run_store.get_run(record.run_id)
    assert admitted is not None
    assert dict(admitted.provenance)["executor"] == _MARKER

    # Conductor's door, wired the way the app wires it: the engine bridge's
    # scoped reader over these same canonical stores.
    import services.engine as engine_mod

    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(
            run_store=run_store,
            run_reader=ScopedRunReader(run_store, canonical_store_for_tests(), project_store),
        ),
    )

    observed = await canonical_runs_for(user, [record.run_id])
    assert record.run_id in observed, "the Evolve Run is not reachable through the door"
    observed_run = observed[record.run_id]
    assert observed_run.provenance["executor"] == _MARKER
    assert dict(observed_run.provenance) == dict(admitted.provenance)

    # The Run's own detail answers by canonical id alone -- no projection row
    # exists for it -- and carries the same physical evidence the marker claims.
    detail = await visible_run_detail(user, record.run_id)
    assert detail is not None
    assert detail["id"] == detail["canonical_run_id"] == record.run_id
    assert detail["status"] == "completed"
    assert detail.get("node_runs"), "inspection must see the NodeRun/Attempt evidence"

    # An observer outside the Workspace gets nothing at all: the marker is not
    # a disclosure channel, and a refusal never invents a Run.
    assert await canonical_runs_for(f"stranger-{uuid.uuid4().hex[:8]}", [record.run_id]) == {}
    await conn.close()
