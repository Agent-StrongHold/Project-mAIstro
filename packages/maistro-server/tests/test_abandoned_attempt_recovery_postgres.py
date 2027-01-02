"""The server cadence reclaims a *killed process's* Attempts from real PostgreSQL.

#2677's integration acceptance, at its literal shape: a separate OS process
holds leased Attempts mid-turn against a durable ``PgRunStore`` and is
``SIGKILL``ed — the Dec 4 credential crash loop's outcome, where the engine's
death stopped every lease renewal at once. A survivor process (fresh
Container, fresh pool, database access restored) starts the shipped
``start_abandoned_attempt_recovery`` cadence and must converge the durable
state: every lapsed Attempt leaves ``RUNNING`` as ``CANCELLED`` + ``RECOVERED``
naming the holder that stopped renewing, its NodeRun and Run parked
``WAITING``, within two cadence intervals after lease expiry — with a
successful sweep recorded from the survivor and the durable before/after
state read from PostgreSQL by an independent pool, not from the dead
process's memory.

The in-memory crashed-engine case
(``test_abandoned_attempt_recovery.py``) pins the loop's convergence
arithmetic; this case pins it against the store the outage actually ran on,
across a real process boundary — no monkeypatched ``renew_lease``, no shared
connection, no in-process unwinding to confuse "worker gave up" with "worker
died". Skipped unless ``MAISTRO_TEST_PG_DSN`` names a migrated database
(the same gate maistro-core's crash-window suites use); with a DSN it needs
no other service: the containers provision their own Workspace at startup.

Evidence rows are durable and deliberately left behind — reclamation history
is the record the issue asks for, and every run mints fresh ids, so re-runs
neither collide with nor depend on earlier ones.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.capabilities.effect_context import default_effect_context
from maistro.container import create_container
from maistro.persistence import _register_json_codecs, close_pool
from maistro.runs.evidence_json import model_of
from maistro.runs.lifecycle import reclaimed_attempt_error
from maistro.runs.model import Attempt, AttemptStatus, CancellationCause, NodeRun, Run, RunStatus
from maistro.testing.postgres import POSTGRES_DSN_ENV, postgres_dsn
from maistro.types.config import AgentConfig
from maistro_server import abandoned_attempt_recovery as cadence
from maistro_server.abandoned_attempt_recovery import (
    start_abandoned_attempt_recovery,
    stop_abandoned_attempt_recovery,
)

try:
    import asyncpg
except ImportError:  # pragma: no cover - guarded by _require_postgres
    asyncpg = None

#: The dead engine's lease shape: long enough that the heartbeat (TTL/3) has
#: renewed at least twice before the kill — the Attempt is genuinely leased,
#: not still inside its first window — short enough that the survivor waits
#: seconds, not minutes, for the lapse.
_LEASE_TTL_S = 2.0

#: The survivor's cadence. Two intervals after lease expiry is the issue's
#: deadline; the grace below is loop scheduling, not logic.
_CADENCE_INTERVAL_S = 0.25
_SETTLE_GRACE_S = 1.5

#: The no-cadence control: long enough that a wrongly-self-scheduling
#: Container (the ADR-019 violation #2677's original investigation hunted)
#: would have swept many times over — a dozen cadence intervals plus several
#: lease TTLs — while staying short enough for a suite.
_NO_CADENCE_WINDOW_S = 3.0

_READY_TIMEOUT_S = 120.0
_LAPSE_TIMEOUT_S = 30.0

#: The survivor's per-sweep log line, as ``tick_abandoned_attempt_recovery``
#: writes it after ``recover_abandoned_attempts`` returns.
_SETTLED_LOG_MARKER = "abandoned_attempt_recovery settled="

_MESSAGES = [{"role": "user", "content": "hi"}]

#: The crashed engine, as its own process. Admits three chat turns, drives
#: each into a mid-dispatch Attempt under a live TTL lease, reports the
#: durable ids, and then just waits — renewal continues until SIGKILL ends
#: the process and every heartbeat with it.
_CRASHED_ENGINE_CHILD = f"""\
import asyncio
import json
import sys
from datetime import timedelta

_MESSAGES = {_MESSAGES!r}


async def main() -> None:
    from maistro.container import create_container
    from maistro.runs.chat_execution import ChatAttemptExecutor
    from maistro.runs.model import AttemptStatus, RunStatus
    from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    from maistro.types.config import AgentConfig

    container = await create_container(
        AgentConfig(router_api_key="test-key", database_url=sys.argv[1])
    )
    from maistro.testing import grant_configured_workspace_membership
    await grant_configured_workspace_membership(container)
    actor = DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    chat_executor = ChatAttemptExecutor(
        container.run_store, lease_ttl=timedelta(seconds={_LEASE_TTL_S})
    )
    triples = []
    for _ in range(3):
        run = await container.chat_admitter.admit(_MESSAGES, actor_principal_id=actor)
        await container.run_store.transition_run(run.run_id, RunStatus.QUEUED)
        run = await container.run_store.transition_run(run.run_id, RunStatus.RUNNING)

        arrived = asyncio.Event()

        async def _dispatch(arrived: asyncio.Event = arrived) -> dict:
            arrived.set()
            await asyncio.sleep(3600)
            raise AssertionError("the crashed dispatch never returns")

        async def _worker(run_id: str = run.run_id) -> None:
            try:
                await chat_executor.execute(
                    run_id=run_id, messages=_MESSAGES, dispatch=_dispatch
                )
            except BaseException:
                pass  # killed mid-turn is the shape; nothing to unwind

        asyncio.create_task(_worker())
        await asyncio.wait_for(arrived.wait(), timeout=30)
        node_run = (await container.run_store.list_node_runs(run.run_id))[0]
        attempt = (await container.run_store.list_attempts(node_run.node_run_id))[0]
        assert attempt.status is AttemptStatus.RUNNING
        assert attempt.execution_lease is not None, "the Attempt must hold a TTL lease"
        triples.append(
            {{
                "run_id": run.run_id,
                "node_run_id": node_run.node_run_id,
                "attempt_id": attempt.attempt_id,
            }}
        )
    print("READY " + json.dumps(triples), flush=True)
    await asyncio.sleep(3600)


asyncio.run(main())
"""


def _child_env() -> dict[str, str]:
    """The child's environment: this suite's floor plus the DSN it is told."""
    env = dict(os.environ)
    env.setdefault("MAISTRO_DRY_RUN", "1")
    env.setdefault("ALLOW_UNSAFE_RESOURCE_OVERRIDES", "true")
    env.setdefault("RATE_LIMIT_PER_MINUTE", "6000")
    env.setdefault("RATE_LIMIT_BURST", "1000")
    env.setdefault("REQUIRE_AUTH", "false")
    env["DATABASE_URL"] = postgres_dsn()
    return env


def _require_postgres() -> tuple[str, Any]:
    """Require a live PostgreSQL DSN + asyncpg when ``MAISTRO_REQUIRE_PG_LEGS`` is set (#2677)."""
    dsn = postgres_dsn()
    require = bool(os.environ.get("MAISTRO_REQUIRE_PG_LEGS"))
    if not dsn:
        if require:
            pytest.fail(
                f"MAISTRO_REQUIRE_PG_LEGS is set but {POSTGRES_DSN_ENV} is empty: "
                "a skipped PostgreSQL recovery leg is untested, not passing (#2677)"
            )
        pytest.skip(f"set {POSTGRES_DSN_ENV} to a migrated PostgreSQL database to run this")
    if asyncpg is None:
        if require:
            pytest.fail("MAISTRO_REQUIRE_PG_LEGS is set but asyncpg is unavailable (#2677)")
        pytest.skip("asyncpg is required for PostgreSQL tests")
    return dsn, asyncpg


async def _independent_pool(dsn: str, driver: Any) -> Any:
    """A pool the survivor's own wiring does not share — the witness pool.

    Every pre- and post-recovery read runs on connections the dead process
    and the survivor's Container share nothing with, the way maistro-core's
    crash-window suites read a restarted process's durable truth.
    """
    return await driver.create_pool(dsn, min_size=1, max_size=2, init=_register_json_codecs)


async def _spawn_crashed_engine() -> list[dict[str, str]]:
    """Run the child, take its durable ids, and SIGKILL it mid-turn."""
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _CRASHED_ENGINE_CHILD,
        postgres_dsn(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_child_env(),
    )
    try:
        line = await asyncio.wait_for(child.stdout.readline(), timeout=_READY_TIMEOUT_S)
        if not line.startswith(b"READY "):
            stderr = await asyncio.wait_for(child.stderr.read(), timeout=30)
            raise AssertionError(
                "the crashed-engine child never reached READY:\n"
                f"{stderr.decode(errors='replace')[-4000:]}"
            )
        triples: list[dict[str, str]] = json.loads(line.decode().removeprefix("READY "))
        assert len(triples) == 3
        child.kill()
        await child.wait()
        return triples
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()


@dataclass
class _Witness:
    """Committed reads of the durable rows, on connections nothing shares.

    One acquire per read: every witness read is its own snapshot, shared
    with neither the dead process nor the survivor's Container pool.
    """

    pool: Any

    async def _row(self, table: str, key: str, id_: str) -> Any:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(f"SELECT payload FROM {table} WHERE {key} = $1", id_)
            assert row is not None, f"{table} row {id_} vanished"
            return row["payload"]

    async def attempt(self, attempt_id: str) -> Any:

        return model_of(Attempt, await self._row("canonical_attempts", "attempt_id", attempt_id))

    async def node_run(self, node_run_id: str) -> Any:

        return model_of(NodeRun, await self._row("canonical_node_runs", "node_run_id", node_run_id))

    async def run(self, run_id: str) -> Any:

        return model_of(Run, await self._row("canonical_runs", "run_id", run_id))


async def _wait_for_expired_lease(
    witness: _Witness, attempt_ids: list[str]
) -> tuple[datetime, dict[str, str]]:
    """Wait out the dead engine's leases; return expiry timestamp and observed holders.

    Before-state evidence: each Attempt must still be RUNNING while its lease
    goes stale — the outage's exact residue, read from PostgreSQL. Captures the
    exact ``execution_lease.holder`` on each pre-sweep row so post-sweep
    assertions verify the actual holder rather than only a message prefix.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _LAPSE_TIMEOUT_S
    while True:
        attempts = [await witness.attempt(a) for a in attempt_ids]
        if all(
            a.execution_lease is not None
            and a.execution_lease.expires_at is not None
            and a.execution_lease.expires_at <= datetime.now(UTC)
            for a in attempts
        ):
            statuses = {a.status for a in attempts}
            assert statuses == {AttemptStatus.RUNNING}, (
                f"before-state must be the outage's RUNNING residue, got {statuses}"
            )
            holders = {
                a.attempt_id: a.execution_lease.holder
                for a in attempts
                if a.execution_lease is not None
            }
            return datetime.now(UTC), holders
        assert loop.time() < deadline, "the killed engine's leases never lapsed"
        await asyncio.sleep(0.05)


async def _wait_until_converged(
    witness: _Witness, triples: list[dict[str, str]], deadline: datetime
) -> list[Any]:
    """Poll the witness until the whole durable state has converged.

    The sweep's two halves (reclaim, then park) are deliberately not atomic:
    a RECOVERED Attempt whose NodeRun still shows RUNNING parks on the next
    reconcile (#232 P5a). The issue's deadline therefore covers the whole
    convergence — Attempts off RUNNING, NodeRuns and Runs parked WAITING —
    not just the first half of it.
    """
    while True:
        attempts = [await witness.attempt(t["attempt_id"]) for t in triples]
        node_runs = [await witness.node_run(t["node_run_id"]) for t in triples]
        runs = [await witness.run(t["run_id"]) for t in triples]
        if (
            all(a.status is AttemptStatus.CANCELLED for a in attempts)
            and all(n.status is RunStatus.WAITING for n in node_runs)
            and all(r.status is RunStatus.WAITING for r in runs)
        ):
            return attempts
        assert datetime.now(UTC) < deadline, (
            "the survivor's cadence did not converge the durable state within two "
            "intervals of lease expiry; durable state: "
            + json.dumps(
                {
                    "attempts": {a.attempt_id: a.status.value for a in attempts},
                    "node_runs": {n.node_run_id: n.status.value for n in node_runs},
                    "runs": {r.run_id: r.status.value for r in runs},
                }
            )
        )
        await asyncio.sleep(0.02)


async def _wait_for_settled_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Poll the captured log until the survivor's ``settled=N`` line appears.

    Convergence is visible to the witness before the sweep that produced it
    has logged: ``recover_abandoned_attempts`` still reads the recovery gauges
    from the store after the rows settle, and the cadence writes
    ``abandoned_attempt_recovery settled=N`` only once that call returns. The
    witness polls every 20 ms, so it can observe the settled rows in that
    window and look at the log a moment too soon.

    Bounded by the same window the convergence wait allows — two cadence
    intervals plus the loop-scheduling grace — measured from now, so a sweep
    that never logs still fails the caller's assertion. Must run inside the
    ``caplog.at_level`` block: once it exits the logger's level is restored and
    the line would be dropped rather than merely late.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 2 * _CADENCE_INTERVAL_S + _SETTLE_GRACE_S
    while True:
        lines = [r.getMessage() for r in caplog.records if _SETTLED_LOG_MARKER in r.getMessage()]
        if lines or loop.time() >= deadline:
            return lines
        await asyncio.sleep(0.02)


async def test_without_a_cadence_the_killed_attempts_stay_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The control: nothing reclaims the dead engine but the scheduled cadence.

    The reclaim test above could pass for the wrong reason if the Container
    swept on its own timer. It must not (ADR-019: importing ``maistro-core``
    never starts work; scheduling is the deployment's act — the missing
    scheduling WAS the outage). A survivor that builds the Container and
    schedules no cadence must leave the lapsed Attempts RUNNING well past
    the point a self-scheduling composition would have converged them.
    """
    dsn, driver = _require_postgres()
    witness_pool = await _independent_pool(dsn, driver)
    try:
        witness = _Witness(witness_pool)
        triples = await _spawn_crashed_engine()
        await _wait_for_expired_lease(witness, [t["attempt_id"] for t in triples])

        container = await create_container(AgentConfig(router_api_key="test-key", database_url=dsn))
        try:
            # A cadence at full speed would have swept ~a dozen times by then.
            monkeypatch.setattr(cadence, "_INTERVAL_S", 0.05)
            await asyncio.sleep(_NO_CADENCE_WINDOW_S)
            for t in triples:
                attempt = await witness.attempt(t["attempt_id"])
                assert attempt.status is AttemptStatus.RUNNING, (
                    f"{t['attempt_id']} was reclaimed without any scheduled cadence — "
                    "something in the Container self-scheduled, the ADR-019 "
                    "violation that produced the outage"
                )
                node = await witness.node_run(t["node_run_id"])
                assert node.status is RunStatus.RUNNING
                run = await witness.run(t["run_id"])
                assert run.status is RunStatus.RUNNING
        finally:
            await container.aclose()
    finally:
        await witness_pool.close()
        default_effect_context.cache_clear()
        await close_pool()


async def test_a_killed_engine_is_reclaimed_from_real_postgres_within_two_intervals(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SIGKILL a lease-holding engine; the survivor's cadence converges the store.

    Durable before-state (read from PostgreSQL after the kill): three Attempts
    RUNNING whose leases have lapsed, their NodeRuns and Runs still RUNNING —
    the outage's exact residue. Durable after-state, within two cadence
    intervals of expiry: every Attempt CANCELLED with cause RECOVERED naming
    the exact pre-sweep holder that stopped renewing, every NodeRun and Run
    parked WAITING, and the survivor's own sweep log recording the settlement.
    """
    dsn, driver = _require_postgres()
    witness_pool = await _independent_pool(dsn, driver)
    try:
        witness = _Witness(witness_pool)
        triples = await _spawn_crashed_engine()
        attempt_ids = [t["attempt_id"] for t in triples]

        expired_at, before_holders = await _wait_for_expired_lease(witness, attempt_ids)

        # The survivor: a fresh Container on the database it just regained —
        # nothing shared with the dead process but the durable rows.
        container = await create_container(AgentConfig(router_api_key="test-key", database_url=dsn))
        try:
            # --- the survivor schedules the cadence and converges ------------
            monkeypatch.setattr(cadence, "_INTERVAL_S", _CADENCE_INTERVAL_S)
            with caplog.at_level("INFO", logger="maistro_server.abandoned_attempt_recovery"):
                assert start_abandoned_attempt_recovery(container) is True
                deadline = expired_at + timedelta(seconds=2 * _CADENCE_INTERVAL_S + _SETTLE_GRACE_S)
                attempts = await _wait_until_converged(witness, triples, deadline)
                # The rows can settle a moment before the sweep logs it.
                settled_lines = await _wait_for_settled_lines(caplog)

            # --- durable AFTER state, asserted from PostgreSQL ---------------
            for a, t in zip(attempts, triples, strict=True):
                assert a.cancellation_cause is CancellationCause.RECOVERED, (
                    "a reclaim is a RECOVERED cancellation, not a user stop"
                )
                expected_reason = reclaimed_attempt_error(before_holders[t["attempt_id"]])
                assert a.error == expected_reason, (
                    "the recovery reason must match the exact pre-sweep expired lease holder "
                    f"{before_holders[t['attempt_id']]!r}, got {a.error!r}"
                )
                node = await witness.node_run(t["node_run_id"])
                assert node.status is RunStatus.WAITING, (
                    "the reclaimed Attempt's NodeRun must park WAITING"
                )
                run = await witness.run(t["run_id"])
                assert run.status is RunStatus.WAITING, (
                    "the reclaimed Attempt's Run must park WAITING"
                )

            # --- a successful sweep, recorded from the survivor --------------
            assert settled_lines, "the survivor must record its successful sweep"
            total = sum(int(msg.rsplit("=", 1)[1]) for msg in settled_lines)
            assert total >= 3, (
                f"the survivor's sweep(s) must account for all 3 Attempts, got {total}"
            )
        finally:
            await stop_abandoned_attempt_recovery()
            await container.aclose()
    finally:
        await witness_pool.close()
        # The pool singleton is loop-bound; leave the next test a fresh one.
        default_effect_context.cache_clear()
        await close_pool()
