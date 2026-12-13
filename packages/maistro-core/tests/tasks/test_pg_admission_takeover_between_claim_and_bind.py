"""Live-PostgreSQL reproduction of the takeover-between-claim-and-bind race (#41).

#1845's joint commit made the Run and its admission binding one transaction,
and its ambiguous-COMMIT reread is fenced to the caller's own generation
(``_own_committed_row`` in ``pg_admission``). The suspect is the ordinary
path's row read: worker A wins ``Claimed(token_A)`` and pauses before its
next row read; A's pending lease lapses and B — a retry of the *same*
submission — takes the row over through the real takeover SQL, rotating the
token, then binds B's Run. A then walks up with its ORIGINAL ticket. The
remediation: later row reads may only VERIFY that A still owns the claim,
never replace A's proof of ownership. The acceptance this file pins: in a
claim-lease takeover, A retains its original ticket and loses cleanly while
B commits exactly one Run; a mutation that restores "any-bound-row replay"
must fail these named tests.

Production wiring only, like ``test_pg_admission_atomicity_live``:
``PgTaskIdempotencyStore.claim`` (whose write-side ``_take_over`` is the
takeover under test), ``TaskRunAdmitter.prepare_run``,
``PgRunStore.insert_prepared_run``, and ``PgRootAdmissionCoordinator`` over
the shared pool. No sleeps and no coordinator mocks: the lease lapse is
constructed by claiming with a later ``now`` — exactly the clock the queue
hands the store — and B's takeover runs through the claim flow's real SQL.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from maistro.projects.pg_scope_store import PgProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.pg_store import PgRunStore
from maistro.tasks.admission import TaskRunAdmitter
from maistro.tasks.idempotency import (
    DERIVED_KEY_PREFIX,
    PENDING_LEASE,
    TASK_SUBMIT_ACTION,
    Claimed,
    PgTaskIdempotencyStore,
    admission_scope_key,
    request_fingerprint,
)
from maistro.tasks.models import TaskCreate, TaskResponse, TaskStatus
from maistro.tasks.pg_admission import (
    AdmissionAlreadyBound,
    AdmissionBound,
    AdmissionRowReplaced,
    PgRootAdmissionCoordinator,
)


async def _wired(
    pg_pool: Any,
) -> tuple[
    str, str, PgTaskIdempotencyStore, PgRunStore, TaskRunAdmitter, PgRootAdmissionCoordinator
]:
    """The production composition on one Workspace, as in the atomicity suite:
    PG claims, PG Run store, the routed admitter's prepare half, and the
    coordinator over the shared pool — what ``wire_execution_spine`` builds
    on the PG tier. Returns the Workspace, a real Project id under it, and
    the four wired halves."""
    workspace = f"issue-41-takeover-{uuid4().hex}"
    projects = PgProjectScopeStore(pg_pool)
    # Provisioned through the canonical authority (#37): the scope store
    # verifies Workspace existence before minting a Root.
    from maistro.testing.postgres import provision_workspace

    await provision_workspace(pg_pool, workspace)
    root = await projects.create_root(workspace)
    project = await projects.create(
        workspace_id=workspace, parent_project_id=root.project_id, name="Takeover admission"
    )
    runs = PgRunStore(pg_pool, project_store=projects)
    claims = PgTaskIdempotencyStore(pg_pool)
    coordinator = PgRootAdmissionCoordinator(pool=pg_pool, insert_run=runs.insert_prepared_run)
    admitter = TaskRunAdmitter(
        runs,
        workspace_id=workspace,
        project_id=project.project_id,
        project_store=projects,
        coordinator=coordinator,
    )
    return workspace, project.project_id, claims, runs, admitter, coordinator


def _request() -> TaskCreate:
    return TaskCreate(description="reconcile me", user_id="user-1")


def _scope_key(workspace: str, request: TaskCreate) -> str:
    return admission_scope_key(
        principal="user-1",
        workspace_id=workspace,
        action=TASK_SUBMIT_ACTION,
        key=f"{DERIVED_KEY_PREFIX}{request_fingerprint(request)}",
    )


def _task(now: datetime, workspace: str) -> TaskResponse:
    return TaskResponse(
        task_id=TaskResponse.new_id(),
        status=TaskStatus.QUEUED,
        description="reconcile me",
        workspace=workspace,
        user_id="user-1",
        tier=2,
        created_at=now,
    )


async def _canonical_run_count(pg_pool: Any, workspace: str) -> int:
    conn: Any
    async with pg_pool.acquire() as conn:
        return int(
            await conn.fetchval(
                "SELECT count(*) FROM canonical_runs WHERE workspace_id = $1", workspace
            )
        )


@pytest.mark.asyncio
async def test_late_owner_after_takeover_loses_cleanly(pg_pool: Any) -> None:
    """Contract (#41, certified by closed #1845 defect A): in a claim-lease
    takeover between claim and bind, A retains its original ticket and loses
    cleanly — its late bind returns AdmissionRowReplaced or raises, never a
    bound-row replay of B's Run — while B commits exactly one Run for the
    submission identity."""
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    workspace, _project_id, claims, runs, admitter, coordinator = await _wired(pg_pool)
    request = _request()
    now_a = datetime.now(UTC)
    scope_key = _scope_key(workspace, request)
    request_json = json.dumps(request.model_dump(mode="json"))
    fingerprint = request_fingerprint(request)

    # Worker A wins the claim through the real store and reads its ticket —
    # the generation A will still hold when it comes back.
    claimed_a = await claims.claim(
        scope_key, fingerprint=fingerprint, request=request_json, now=now_a
    )
    assert isinstance(claimed_a, Claimed)
    claim_a = await claims.get(scope_key)
    assert claim_a is not None and not claim_a.admitted

    # A's lease lapses — no sleep: the store's clock is the claim's ``now`` —
    # and B, a retry of the same submission, claims through the real flow:
    # the insert refuses, the read classifies A's lapsed unbound claim, and
    # the write-side takeover SQL rotates the token.
    now_b = now_a + PENDING_LEASE + timedelta(seconds=1)
    claimed_b = await claims.claim(
        scope_key, fingerprint=fingerprint, request=request_json, now=now_b
    )
    assert isinstance(claimed_b, Claimed)
    claim_b = await claims.get(scope_key)
    assert claim_b is not None
    assert claim_b.claim_token != claim_a.claim_token

    # B binds B's Run through the real coordinator: one joint commit.
    task_b = _task(now_b, workspace)
    bound_b = await coordinator.bind_admission(
        scope_key=scope_key,
        claim=claim_b,
        task_id=task_b.task_id,
        prepare_run=lambda: admitter.prepare_run(task_b),
    )
    assert isinstance(bound_b, AdmissionBound)

    # A returns with its ORIGINAL claim record and asks to bind.
    task_a = _task(now_a, workspace)
    late: object
    try:
        late = await coordinator.bind_admission(
            scope_key=scope_key,
            claim=claim_a,
            task_id=task_a.task_id,
            prepare_run=lambda: admitter.prepare_run(task_a),
        )
    except Exception as exc:  # the contract allows a clean loss by raising
        late = exc

    # The contract: A must lose cleanly — AdmissionRowReplaced or an
    # exception. A bound-row replay would hand A B's Run as though A had
    # earned it: the takeover rotated A's proof of ownership away, and the
    # row read may verify that, never replace A's ticket with the
    # successor's binding.
    assert isinstance(late, (AdmissionRowReplaced, Exception)), (
        f"defect A: A's late bind must lose cleanly after a claim-lease takeover, got {late!r}"
    )

    # A retains its original ticket: A's side is untouched and carries no
    # receipt for work it did not commit.
    assert claim_a.claim_token != claim_b.claim_token
    assert claim_a.task_id is None and claim_a.run_id is None

    # B commits exactly one Run: the row names B's receipt, and the
    # Workspace's canonical table holds that Run alone.
    row = await claims.get(scope_key)
    assert row is not None
    assert row.admitted
    assert row.claim_token == claim_b.claim_token
    assert row.task_id == task_b.task_id
    assert row.run_id == bound_b.run_id
    assert await _canonical_run_count(pg_pool, workspace) == 1
    run_b = await runs.get_run(bound_b.run_id)
    assert run_b is not None
    assert run_b.status is RunStatus.QUEUED


@pytest.mark.asyncio
async def test_late_owner_of_own_bound_generation_replays_own_run(pg_pool: Any) -> None:
    """Control: when the row was bound by A's OWN generation, A's late bind
    with its original ticket is the honest replay — AdmissionAlreadyBound
    carrying A's Run — and still exactly one Run exists. The takeover fence
    must refuse the successor's binding without breaking this replay."""
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    workspace, _project_id, claims, _runs, admitter, coordinator = await _wired(pg_pool)
    request = _request()
    now = datetime.now(UTC)
    scope_key = _scope_key(workspace, request)
    request_json = json.dumps(request.model_dump(mode="json"))

    outcome = await claims.claim(
        scope_key, fingerprint=request_fingerprint(request), request=request_json, now=now
    )
    assert isinstance(outcome, Claimed)
    claim_a = await claims.get(scope_key)
    assert claim_a is not None and not claim_a.admitted

    task = _task(now, workspace)
    bound = await coordinator.bind_admission(
        scope_key=scope_key,
        claim=claim_a,
        task_id=task.task_id,
        prepare_run=lambda: admitter.prepare_run(task),
    )
    assert isinstance(bound, AdmissionBound)

    # A rereads with its original (pre-bind) ticket, as a restarted process
    # would: the row is bound by A's own generation, so the answer is the
    # honest replay of A's Run — not a refusal, and not a second Run.
    task_retry = _task(now, workspace)
    replay = await coordinator.bind_admission(
        scope_key=scope_key,
        claim=claim_a,
        task_id=task_retry.task_id,
        prepare_run=lambda: admitter.prepare_run(task_retry),
    )
    assert isinstance(replay, AdmissionAlreadyBound)
    assert replay.record.claim_token == claim_a.claim_token
    assert replay.record.task_id == task.task_id
    assert replay.record.run_id == bound.run_id
    assert await _canonical_run_count(pg_pool, workspace) == 1
