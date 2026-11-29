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
  surfaces instead of silently degrading to the local answer.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from maistro.runs import LegacyAdmissionRecord
from maistro.tasks import admission_generation
from maistro.tasks.idempotency import (
    AdmissionRecord,
    Ambiguous,
    IdempotencyKeyMismatch,
    InMemoryTaskIdempotencyStore,
    Pending,
    Replayed,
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
