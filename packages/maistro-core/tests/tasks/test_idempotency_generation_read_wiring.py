"""Stage-1 consumption wiring: the #1852 classifier reads live claim rows.

The M1-B1 coordination contract (``docs/coordination/41-draft.md``) makes the
#1851 identity vocabulary and the #1852 read-side classifier the live claim
loop's first reader of an existing row — inertly. These tests pin that exact
shape:

- the classifier answers only the three verdicts it governs (inclusive expiry
  -> ``takeover``, unexpired payload mismatch -> the 409 class, a bound row ->
  ``replayed``), and each coincides with the live :func:`_assess` answer;
- every legacy lease-state verdict (pending, lapsed unbound, begun ambiguous)
  and every row the exact DTO constructors refuse defers to the live
  assessment — the deferral is the inertness contract;
- the thread is load-bearing: the claim flow really calls the classifier with
  the decoded record, a fresh INSERT consults nobody, and a classifier crash
  surfaces instead of silently degrading to the local answer;
- the thread's soundness rests on one writer invariant — any write that
  completes the ``task_id``/``run_id`` pair stamps ``completed_at`` in the
  same write — pinned behaviorally over the backends CI drives and
  source-level over the PG statements and the joint-commit bind, with the
  one divergent (pair-without-stamp) shape shown writer-unreachable.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite
import pytest

from maistro.runs import LegacyAdmissionRecord
from maistro.tasks import admission_generation, idempotency, pg_admission
from maistro.tasks.idempotency import (
    AdmissionRecord,
    Ambiguous,
    Claimed,
    IdempotencyKeyMismatch,
    InMemoryTaskIdempotencyStore,
    Pending,
    Replayed,
    SqliteTaskIdempotencyStore,
    TaskIdempotencyStore,
    _assess,
    _generation_read_verdict,
)

FP = "a" * 64
FP_OTHER = "b" * 64
SCOPE = "c" * 64
REQUEST = json.dumps({"kind": "TaskCreate", "name": "do-thing"})
RECEIPT = "task-1"
RUN = "run-1"

CREATED_US = 1_000_000_000_000_000
WINDOW_US = 24 * 60 * 60 * 1_000_000
LEASE_US = 30 * 1_000_000
EXPIRES_US = CREATED_US + WINDOW_US


def _now(us: int) -> datetime:
    return datetime.fromtimestamp(us / 1_000_000, tz=UTC)


def _row(
    *,
    task_id: str | None = None,
    run_id: str | None = None,
    completed_at_us: int = 0,
    created_at_us: int = CREATED_US,
    expires_at_us: int = EXPIRES_US,
    lease_expires_at_us: int = CREATED_US + LEASE_US,
    fingerprint: str = FP,
    request: str = REQUEST,
) -> AdmissionRecord:
    return AdmissionRecord(
        claim_token=uuid.uuid4().hex,
        fingerprint=fingerprint,
        request=request,
        task_id=task_id,
        run_id=run_id,
        completed_at_us=completed_at_us,
        created_at_us=created_at_us,
        expires_at_us=expires_at_us,
        lease_expires_at_us=lease_expires_at_us,
    )


def _classify(store: InMemoryTaskIdempotencyStore, record: AdmissionRecord, fp: str, now_us: int):
    """``_classify_claim`` as the claim flow calls it, with the outcome."""
    return store._classify_claim(record, fingerprint=fp, now_us=now_us)


def _answer(store: InMemoryTaskIdempotencyStore, record: AdmissionRecord, fp: str, now_us: int):
    """The observable answer: an outcome variant, the 409 class, or ``None``
    for a takeover the method must leave to the write-side guard."""
    try:
        return _classify(store, record, fp, now_us)
    except IdempotencyKeyMismatch:
        return IdempotencyKeyMismatch


def _expected(store: InMemoryTaskIdempotencyStore, record: AdmissionRecord, fp: str, now_us: int):
    """What the unthreaded flow would answer: ``_assess`` mapped as before."""
    kind = _assess(record, fingerprint=fp, now_us=now_us)
    return {
        "mismatch": IdempotencyKeyMismatch,
        "replayed": Replayed,
        "pending": Pending,
        "ambiguous": Ambiguous,
        "takeover": None,
    }[kind]


def assert_same_answer(
    store: InMemoryTaskIdempotencyStore, record: AdmissionRecord, fp: str, now_us: int
) -> None:
    expected = _expected(store, record, fp, now_us)
    got = _answer(store, record, fp, now_us)
    if expected is None:
        assert got is None
    elif expected is IdempotencyKeyMismatch:
        assert got is IdempotencyKeyMismatch
    else:
        assert isinstance(got, expected)


# ---------------------------------------------------------------------------
# The three verdicts the classifier governs — and they must not be new answers.
# ---------------------------------------------------------------------------


def test_inclusive_expiry_is_governed_and_answers_the_live_takeover() -> None:
    # At and past the stored deadline the classifier (not the local tail)
    # answers; the answer is exactly the live takeover in both payload states.
    for fp in (FP, FP_OTHER):
        for now_us in (EXPIRES_US, EXPIRES_US + 1):
            record = _row()
            verdict = _generation_read_verdict(record, fingerprint=fp, now_us=now_us)
            assert verdict == "takeover"
            assert verdict == _assess(record, fingerprint=fp, now_us=now_us)


def test_unexpired_mismatch_is_governed_and_answers_the_live_409_class() -> None:
    record = _row()
    now_us = CREATED_US + 1
    verdict = _generation_read_verdict(record, fingerprint=FP_OTHER, now_us=now_us)
    assert verdict == "mismatch"
    assert verdict == _assess(record, fingerprint=FP_OTHER, now_us=now_us)
    store = InMemoryTaskIdempotencyStore()
    with pytest.raises(IdempotencyKeyMismatch):
        _classify(store, record, FP_OTHER, now_us)


def test_a_bound_row_is_governed_and_answers_the_live_replay() -> None:
    # Both binding columns plus the outcome stamp: the exact row every writer
    # (complete, resolve_run, the joint commit) leaves behind.
    record = _row(task_id=RECEIPT, run_id=RUN, completed_at_us=CREATED_US + 5)
    now_us = CREATED_US + 6
    verdict = _generation_read_verdict(record, fingerprint=FP, now_us=now_us)
    assert verdict == "replayed"
    assert verdict == _assess(record, fingerprint=FP, now_us=now_us)
    store = InMemoryTaskIdempotencyStore()
    assert isinstance(_classify(store, record, FP, now_us), Replayed)


# ---------------------------------------------------------------------------
# The legacy lease-state domain defers — the inertness contract.
# ---------------------------------------------------------------------------


def test_legacy_lease_states_defer_to_the_live_assessment() -> None:
    cases = [
        # A live unbound lease: pending.
        _row(),
        # A lapsed unbound lease: the write-side guard's takeover.
        _row(lease_expires_at_us=CREATED_US + 1),
        # A begun claim whose lease lapsed: ambiguous until discovery resolves
        # it — the classifier deliberately says LEGACY_UNRESOLVED, and must
        # not change the live answer.
        _row(task_id=RECEIPT, lease_expires_at_us=CREATED_US + 1),
        # Admitted with no run id (complete ran, run_id was None): admitted
        # replays in the live flow even though the pair never completed.
        _row(task_id=RECEIPT, completed_at_us=CREATED_US + 5),
    ]
    now_us = CREATED_US + LEASE_US + 1
    for record in cases:
        live = _assess(record, fingerprint=FP, now_us=now_us)
        assert _generation_read_verdict(record, fingerprint=FP, now_us=now_us) is None, (
            "the classifier must not govern the legacy lease-state domain"
        )
        assert_same_answer(InMemoryTaskIdempotencyStore(), record, FP, now_us)
        assert live is not None


def test_rows_the_exact_dto_constructors_refuse_defer_unchanged() -> None:
    # A request string that is not exactly one JSON object, a fingerprint the
    # hex64 shape rule rejects, and a zero-or-negative window: all served
    # today, all outside the vocabulary, all answered exactly as before.
    cases = [
        _row(request="not-json"),
        _row(request="[]"),
        _row(fingerprint="not-hex"),
        _row(expires_at_us=CREATED_US),  # zero window: constructor refuses
        # Identity strings the AdmissionBinding constructor refuses (the
        # store writers accept them, so a persisted row can carry them): the
        # binding build is inside the guarded block, so these defer to the
        # live assessment instead of raising past the claim flow.
        _row(task_id="", run_id=RUN, completed_at_us=CREATED_US + 5),
        _row(task_id=RECEIPT, run_id="  ", completed_at_us=CREATED_US + 5),
        _row(task_id=" padded ", run_id=RUN, completed_at_us=CREATED_US + 5),
    ]
    now_us = CREATED_US + 1
    for record in cases:
        live = _assess(record, fingerprint=FP, now_us=now_us)
        assert _generation_read_verdict(record, fingerprint=FP, now_us=now_us) is None
        assert_same_answer(InMemoryTaskIdempotencyStore(), record, FP, now_us)
        assert live is not None


def test_classifier_verdicts_never_diverge_from_the_live_assessment() -> None:
    """Whole-domain sweep: the thread can only ever echo the live answer.

    Every row shape the backends can hold x both arrival fingerprints x every
    interesting observation instant, at and around each boundary. A verdict
    from the thread must equal the live ``_assess`` verdict; ``None`` defers
    and the mapped outcome must equal the unthreaded oracle's.

    The one shape the sweep omits is the pair without the stamp — the single
    shape where the two answers may diverge — shown writer-unreachable by the
    invariant section below.
    """
    rows = [
        _row(),  # pending lease
        _row(lease_expires_at_us=CREATED_US + 1),  # lapsed, unbound
        _row(task_id=RECEIPT, lease_expires_at_us=CREATED_US + 1),  # begun, lapsed
        _row(task_id=RECEIPT, run_id=RUN, completed_at_us=CREATED_US + 5),  # bound
        _row(task_id=RECEIPT, completed_at_us=CREATED_US + 5),  # one-sided outcome
        _row(lease_expires_at_us=EXPIRES_US + 1),  # lease past the deadline
        _row(request="not-json", task_id=RECEIPT),  # undecodable request
    ]
    observations = [
        CREATED_US - 1,
        CREATED_US,
        CREATED_US + LEASE_US - 1,
        CREATED_US + LEASE_US,
        CREATED_US + LEASE_US + 1,
        EXPIRES_US - 1,
        EXPIRES_US,
        EXPIRES_US + 1,
    ]
    store = InMemoryTaskIdempotencyStore()
    checked = 0
    for record in rows:
        for fp in (FP, FP_OTHER):
            for now_us in observations:
                live = _assess(record, fingerprint=fp, now_us=now_us)
                verdict = _generation_read_verdict(record, fingerprint=fp, now_us=now_us)
                assert verdict is None or verdict == live
                assert_same_answer(store, record, fp, now_us)
                checked += 1
    assert checked > 100


# ---------------------------------------------------------------------------
# The thread is load-bearing in the claim flow itself.
# ---------------------------------------------------------------------------


async def test_a_seeded_row_reaches_the_classifier_as_a_legacy_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[object] = []
    real = admission_generation._assess

    def spy(record: object, *, fingerprint: str, now_us: int):
        seen.append(record)
        return real(record, fingerprint=fingerprint, now_us=now_us)  # type: ignore[arg-type]

    monkeypatch.setattr(admission_generation, "_assess", spy)
    store = InMemoryTaskIdempotencyStore()
    record = _row()
    store._rows[SCOPE] = record
    # Inside the live pending lease, the seeded row is read, classified, and
    # answered Pending — with the classifier having seen the decoded record.
    outcome = await store.claim(SCOPE, fingerprint=FP, request=REQUEST, now=_now(CREATED_US + 1))
    assert isinstance(outcome, Pending)
    assert len(seen) == 1
    assert isinstance(seen[0], LegacyAdmissionRecord)
    assert seen[0].fingerprint == FP


async def test_a_fresh_insert_consults_nobody(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []
    real = admission_generation._assess

    def spy(record: object, *, fingerprint: str, now_us: int):
        seen.append(record)
        return real(record, fingerprint=fingerprint, now_us=now_us)  # type: ignore[arg-type]

    monkeypatch.setattr(admission_generation, "_assess", spy)
    store = InMemoryTaskIdempotencyStore()
    outcome = await store.claim(SCOPE, fingerprint=FP, request=REQUEST, now=_now(CREATED_US))
    assert outcome.token
    assert seen == []


async def test_a_classifier_crash_surfaces_instead_of_degrading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(record: object, *, fingerprint: str, now_us: int):
        raise RuntimeError("classifier exploded")

    monkeypatch.setattr(admission_generation, "_assess", boom)
    store = InMemoryTaskIdempotencyStore()
    store._rows[SCOPE] = _row()
    with pytest.raises(RuntimeError, match="classifier exploded"):
        await store.claim(SCOPE, fingerprint=FP, request=REQUEST, now=_now(CREATED_US + 1))


def test_the_window_is_fixed_at_the_record_not_the_clock() -> None:
    # The classifier reads the row's own deadline (expiry inclusive), never a
    # free-running clock: the same record classified against two instants one
    # microsecond apart flips governed/deferred exactly at the boundary.
    record = _row()
    before = _generation_read_verdict(record, fingerprint=FP, now_us=EXPIRES_US - 1)
    at = _generation_read_verdict(record, fingerprint=FP, now_us=EXPIRES_US)
    assert before is None or before == "takeover"
    assert at == "takeover"


def test_replay_window_matches_the_store_constant() -> None:
    # Guard the test constants against drift: the sweep's window must be the
    # shipped replay window so "expired" in these tests means what production
    # means.
    from maistro.tasks.idempotency import DEFAULT_REPLAY_WINDOW

    assert timedelta(microseconds=WINDOW_US) == DEFAULT_REPLAY_WINDOW


# ---------------------------------------------------------------------------
# Why REPLAYED-on-pair is sound: the pair-implies-stamp writer invariant.
# ---------------------------------------------------------------------------


def test_the_pair_without_a_stamp_is_the_one_divergent_shape_no_writer_makes() -> None:
    """The thread reads the pair; the live assessment reads the stamp.

    A row carrying the ``task_id``/``run_id`` pair with ``completed_at == 0``
    is the one shape where the thread's verdict and the live ``_assess``
    answer differ: wired, ``replayed`` either way; unwired, ``pending``
    inside the lease and ``ambiguous`` past it. No writer can produce that
    row — every statement that completes the pair stamps ``completed_at`` in
    the same write, and both resets clear pair and stamp together (pinned in
    the two invariant tests below) — so on every reachable row the thread
    echoes the live answer, which the whole-domain sweep proves by carrying
    no such row.
    """
    unstamped_pair = _row(task_id=RECEIPT, run_id=RUN)  # completed_at_us = 0
    inside = CREATED_US + 1
    outside = CREATED_US + LEASE_US + 1
    assert _generation_read_verdict(unstamped_pair, fingerprint=FP, now_us=inside) == "replayed"
    assert _assess(unstamped_pair, fingerprint=FP, now_us=inside) == "pending"
    assert _generation_read_verdict(unstamped_pair, fingerprint=FP, now_us=outside) == "replayed"
    assert _assess(unstamped_pair, fingerprint=FP, now_us=outside) == "ambiguous"


async def _checked_row(store: TaskIdempotencyStore, scope: str) -> AdmissionRecord | None:
    """The row after one writer step, with the invariant asserted on it."""
    row = await store.get(scope)
    if row is not None:
        assert row.task_id is None or row.run_id is None or row.completed_at_us != 0, (
            "pair-implies-stamp: a row carrying the task_id/run_id pair must "
            "carry the completed_at stamp"
        )
    return row


async def _drive_every_writer(store: TaskIdempotencyStore) -> None:
    """Drive every shipped writer once; assert the invariant after each step."""
    now = _now(CREATED_US)

    # claim/_insert: a fresh row carries neither pair nor stamp.
    claimed = await store.claim("scope-claim", fingerprint=FP, request=REQUEST, now=now)
    assert isinstance(claimed, Claimed)
    row = await _checked_row(store, "scope-claim")
    assert row is not None and row.completed_at_us == 0

    # begin: announces the receipt — half a pair, no stamp, therefore no pair.
    assert await store.begin("scope-claim", token=claimed.token, task_id=RECEIPT, now=now)
    row = await _checked_row(store, "scope-claim")
    assert row is not None and row.task_id == RECEIPT and row.run_id is None

    # resolve_run (discovery's write): completes the pair — stamped in the
    # same write.
    assert await store.resolve_run("scope-claim", task_id=RECEIPT, run_id=RUN)
    row = await _checked_row(store, "scope-claim")
    assert row is not None and row.run_id == RUN and row.completed_at_us != 0

    # complete: forms the pair on a fresh generation — stamped in the same
    # write. The successor claim comes from take_over_resolved on a begun row
    # whose lease lapsed, and that reset clears pair and stamp together.
    begun = await store.claim("scope-bind", fingerprint=FP, request=REQUEST, now=now)
    assert isinstance(begun, Claimed)
    assert await store.begin("scope-bind", token=begun.token, task_id=RECEIPT, now=now)
    successor = await store.take_over_resolved(
        "scope-bind",
        task_id=RECEIPT,
        fingerprint=FP,
        request=REQUEST,
        now=_now(CREATED_US + 3 * LEASE_US),
    )
    assert isinstance(successor, Claimed)
    row = await _checked_row(store, "scope-bind")
    assert row is not None and row.task_id is None and row.run_id is None
    assert row.completed_at_us == 0
    assert await store.complete("scope-bind", token=successor.token, task_id=RECEIPT, run_id=RUN)
    row = await _checked_row(store, "scope-bind")
    assert row is not None and row.run_id == RUN and row.completed_at_us != 0

    # complete without a run id: a one-sided outcome — stamped, but never a
    # pair, so the read side's pair test cannot fire on it.
    lone = await store.claim("scope-onesided", fingerprint=FP, request=REQUEST, now=now)
    assert isinstance(lone, Claimed)
    assert await store.complete("scope-onesided", token=lone.token, task_id=RECEIPT, run_id=None)
    row = await _checked_row(store, "scope-onesided")
    assert row is not None and row.task_id == RECEIPT and row.run_id is None
    assert row.completed_at_us != 0

    # The flow's takeover of a lapsed unbound claim: a fresh Claimed on a row
    # that still carries neither pair nor stamp.
    stalled = await store.claim("scope-takeover", fingerprint=FP, request=REQUEST, now=now)
    assert isinstance(stalled, Claimed)
    taken = await store.claim(
        "scope-takeover",
        fingerprint=FP,
        request=REQUEST,
        now=_now(CREATED_US + 3 * LEASE_US),
    )
    assert isinstance(taken, Claimed) and taken.token != stalled.token
    row = await _checked_row(store, "scope-takeover")
    assert row is not None and row.task_id is None and row.run_id is None
    assert row.completed_at_us == 0


async def test_every_shipped_writer_that_forms_the_pair_stamps_it_in_the_same_write(
    tmp_path: Path,
) -> None:
    """Driven proof of the writer invariant over the backends CI runs.

    The read side answers REPLAYED from the ``task_id``/``run_id`` pair
    alone, so the thread's soundness rests on exactly one property of the
    writers: any write that completes the pair stamps ``completed_at`` in the
    same write, and any write that clears a member of the pair clears the
    other member and the stamp with it. Every writer the in-memory store
    (the Python writers) and the SQLite store (the statements CI can
    execute) ship is driven above, and no reachable row ever carries the
    pair without the stamp. The PG store's statements and the joint-commit
    bind need a live pool this suite does not assume; the source-level
    invariant test below pins those.
    """
    conn = await aiosqlite.connect(tmp_path / "idempotency.db")
    sqlite_store = SqliteTaskIdempotencyStore(conn)
    await sqlite_store.ensure_schema()
    try:
        for store in (InMemoryTaskIdempotencyStore(), sqlite_store):
            await _drive_every_writer(store)
    finally:
        await conn.close()


def _update_task_idempotency_statements(path: Path) -> list[str]:
    """Every shipped ``UPDATE task_idempotency`` statement literal in a source."""
    statements: list[str] = []
    for literal in re.findall(r'"""(.*?)"""', path.read_text(encoding="utf-8"), re.S):
        if re.search(r"\bUPDATE\s+task_idempotency\b", literal):
            statements.append(literal)
    return statements


def _set_targets(statement: str) -> dict[str, str]:
    """One UPDATE's SET clause as ``{column: assigned text}``.

    Commas inside parentheses (the bind's ``clock_timestamp`` expression) do
    not split assignments.
    """
    set_clause = statement.split("SET", 1)[1].split("WHERE", 1)[0]
    targets: dict[str, str] = {}
    depth = 0
    pieces: list[str] = []
    current: list[str] = []
    for ch in set_clause:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            pieces.append("".join(current))
            current = []
        else:
            current.append(ch)
    pieces.append("".join(current))
    for piece in pieces:
        if "=" not in piece:
            continue
        target, value = piece.split("=", 1)
        targets[target.strip().lower()] = value.strip()
    return targets


def test_every_sql_writer_that_forms_the_pair_stamps_it_in_the_same_statement() -> None:
    """Source-level pin of the writer invariant over the SQL CI cannot drive.

    The SQLite statements are re-proven for real above; this test pins the
    same invariant over the PG store's statements and the joint-commit bind
    (``pg_admission._BIND_SQL``), which this suite cannot execute without a
    pool. A stage-2 writer rewrite that breaks the shape — a bind that sets
    the pair without the stamp, or a reset that clears one member without the
    other — fails here before it can make the classifier replay a row the
    live assessment would not call admitted.
    """
    statements = _update_task_idempotency_statements(Path(idempotency.__file__))
    bind = _update_task_idempotency_statements(Path(pg_admission.__file__))
    # Non-vacuous: each idempotency backend ships five UPDATE writers (take
    # over, begin, complete, resolve_run, take_over_resolved), and the
    # joint-commit bind is the one row-writer pg_admission owns.
    assert len(statements) >= 10, "the writer inventory itself moved; re-pin"
    assert len(bind) == 1, "pg_admission grew a row writer; re-pin the invariant"
    for statement in (*statements, *bind):
        targets = _set_targets(statement)
        run_id = targets.get("run_id")
        task_id = targets.get("task_id")
        completed_at = targets.get("completed_at")
        if run_id is not None and run_id.upper() != "NULL":
            # Completing the pair stamps the outcome in the same statement.
            assert completed_at is not None and completed_at.upper() not in ("0", "NULL"), (
                f"a writer completes the pair without stamping it:\n{statement}"
            )
        if task_id is not None and task_id.upper() == "NULL":
            # A reset clears pair and stamp together.
            assert run_id is not None and run_id.upper() == "NULL", (
                f"a reset clears task_id without clearing run_id:\n{statement}"
            )
            assert completed_at is not None and completed_at.strip() == "0", (
                f"a reset clears the pair without clearing the stamp:\n{statement}"
            )
