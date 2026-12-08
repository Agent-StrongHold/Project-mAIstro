"""Concurrent-signup evidence for trial entitlements (#2715).

The acceptance criterion is "concurrent signup and retry cannot duplicate
trial". These tests race real store instances — separate event loops, threads
and OS processes — against one shared SQLite file, the same deployment shape
`SqliteInvocationQuota` documents: every transaction on its own connection
under BEGIN IMMEDIATE, with the one-trial-per-subject unique index as the
durable backstop.
"""

from __future__ import annotations

import asyncio
import multiprocessing
import sqlite3
from multiprocessing.queues import Queue
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from maistro.quota.entitlements import EntitlementPolicy, GrantReceipt
from maistro.quota.sqlite_entitlements import SqliteEntitlementStore

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("integration")]


def trial_policy() -> EntitlementPolicy:
    return EntitlementPolicy(
        policy_id="trial-d1",
        kind="trial",
        term_seconds=14 * 86_400,
        credits_microchips=5_000_000,
        elevated_limits=(),
        source_decision="decision:D1-ratified",
    )


async def _prepare(path: Path) -> SqliteEntitlementStore:
    store = SqliteEntitlementStore(path, clock=lambda: 1_000_000.0)
    await store.ensure_schema()
    await store.register_policy(trial_policy())
    return store


@pytest_asyncio.fixture
async def prepared_path(tmp_path: Path) -> Path:
    path = tmp_path / "entitlements.sqlite"
    await _prepare(path)
    return path


@pytest.mark.asyncio
async def test_interleaved_loops_cannot_double_allocate_one_trial(
    prepared_path: Path,
) -> None:
    """Two live store instances race the same subject; exactly one wins."""
    first = SqliteEntitlementStore(prepared_path, clock=lambda: 1_000_000.0)
    second = SqliteEntitlementStore(prepared_path, clock=lambda: 1_000_000.0)
    receipts: list[GrantReceipt] = await asyncio.gather(
        first.allocate("acct-1", policy_id="trial-d1", allocation_key="signup:a:loop-1"),
        second.allocate("acct-1", policy_id="trial-d1", allocation_key="signup:a:loop-2"),
    )
    created = [receipt for receipt in receipts if receipt.created]
    assert len(created) == 1
    assert receipts[0].grant.grant_id == receipts[1].grant.grant_id
    with sqlite3.connect(prepared_path) as conn:
        rows = conn.execute(
            "SELECT COUNT(*) FROM entitlement_grants WHERE subject_id = 'acct-1'"
        ).fetchone()
    assert rows[0] == 1


@pytest.mark.asyncio
async def test_concurrent_distinct_subjects_each_get_their_own_trial(
    prepared_path: Path,
) -> None:
    store = SqliteEntitlementStore(prepared_path, clock=lambda: 1_000_000.0)
    subjects = [f"acct-{n}" for n in range(6)]
    receipts = await asyncio.gather(
        *(
            store.allocate(subject, policy_id="trial-d1", allocation_key=f"signup:{subject}")
            for subject in subjects
        )
    )
    assert all(receipt.created for receipt in receipts)
    assert {receipt.grant.subject_id for receipt in receipts} == set(subjects)


def _process_signup(path: str, barrier: Any, queue: Queue[str], key: str) -> None:
    """One OS process = one signup attempt; barrier aligns the race."""

    async def run() -> None:
        store = SqliteEntitlementStore(path, clock=lambda: 1_000_000.0)
        barrier.wait(timeout=15)
        try:
            receipt = await store.allocate("acct-race", policy_id="trial-d1", allocation_key=key)
            queue.put(f"created={receipt.created}:{receipt.grant.grant_id}")
        except Exception as error:
            queue.put(f"error={type(error).__name__}")
        barrier.wait(timeout=15)

    asyncio.run(run())


@pytest.mark.asyncio
async def test_two_os_processes_cannot_sign_the_same_trial_up_twice(
    prepared_path: Path,
) -> None:
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    queue: Queue[str] = context.Queue()
    processes = [
        context.Process(
            target=_process_signup,
            args=(str(prepared_path), barrier, queue, f"signup:proc-{index}"),
        )
        for index in range(2)
    ]
    for process in processes:
        process.start()
    try:
        results = [await asyncio.to_thread(queue.get, True, 20) for _ in processes]
        for process in processes:
            await asyncio.to_thread(process.join, 20)
            assert process.exitcode == 0
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
        queue.close()
    grants = [line for line in results if line.startswith("created=")]
    assert len(grants) == 2
    created_flags = [line.split(":")[0] for line in grants]
    assert sorted(flag.split("=")[1] for flag in created_flags) == ["False", "True"]
    grant_ids = {line.split(":", 1)[1] for line in grants}
    assert len(grant_ids) == 1
    with sqlite3.connect(prepared_path) as conn:
        rows = conn.execute(
            "SELECT COUNT(*) FROM entitlement_grants WHERE subject_id = 'acct-race'"
        ).fetchone()
    assert rows[0] == 1
