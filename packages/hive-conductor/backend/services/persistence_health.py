"""Per-family persistence health — what /health reports about durable state (#333).

Health has to answer, for each Conductor state family, not only which
durability/ack mode it is *configured* for but what has *actually happened*
to it: the last initialization or write failure and whether the family has
written successfully since. A mode label alone can go stale — a family whose
acknowledged write just failed must not keep presenting itself as if
everything were fine, and a family that recovered after a failure must not
stay branded with the failure forever.

This module is the recorder the write paths call and the report ``/health``
reads. It records **outcomes, never values**: the exception class name and
when it happened, not the message — ``/health`` is a public liveness probe,
and store refusals can echo payloads. The full failure is already in the logs
(``State._writer_loop`` logs it with a traceback; the record stores re-raise
it typed), so an operator joins on the timestamp.

Every call is fail-soft: recording must never turn a healthy write into a
failure or mask the original error. The write paths that feed it keep their
own acknowledgement contracts; this is a witness, not a gate.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

#: The state families /health reports. One explicit effective backend each:
#: every model/JSON store rides the single ``kv_store`` State database, and the
#: three record stores each own their one namespace in it.
FAMILY_MODEL_JSON_STORES = "model_json_stores"
FAMILY_SETTINGS = "settings"
FAMILY_PROFILES = "profiles"
FAMILY_REGISTRATION_POLICY = "registration_policy"
#: One-time external interaction invitations (#2713): its own namespace in the
#: same kv_store, with the acknowledgement rule below.
FAMILY_INTERACTION_INVITATIONS = "interaction_invitations"

ALL_FAMILIES = (
    FAMILY_MODEL_JSON_STORES,
    FAMILY_SETTINGS,
    FAMILY_PROFILES,
    FAMILY_REGISTRATION_POLICY,
    FAMILY_INTERACTION_INVITATIONS,
)

#: Recovery states a family can report.
#: - ``ok``: no failure has been recorded (fresh process, or init succeeded).
#: - ``init-failed``: the last persistence initialization attempt failed.
#: - ``write-failed``: the last acknowledged-write attempt raised.
#: - ``recovered``: a write failed at least once, and a later one landed.
RECOVERY_OK = "ok"
RECOVERY_INIT_FAILED = "init-failed"
RECOVERY_WRITE_FAILED = "write-failed"
RECOVERY_RECOVERED = "recovered"

_MAX_ERRORS_PER_FAMILY = 5

_lock = threading.Lock()
_errors: dict[str, list[dict[str, Any]]] = {}
_recovery: dict[str, str] = dict.fromkeys(ALL_FAMILIES, RECOVERY_OK)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _record_error(
    key: str,
    exc: BaseException,
    phase: str,
    recovery: dict[str, str] | None = None,
) -> None:
    """Append one outcome record and apply the resulting recovery state in
    the same critical section. Splitting the two would let a concurrent
    success land between them, observe the pre-failure state, do nothing,
    and then be overwritten by the stale failure (health would report an
    unrecovered failure despite a later acknowledged write). The message is
    deliberately not recorded: ``/health`` is unauthenticated, and refusal
    text can echo payloads."""
    entry = {
        "phase": phase,
        "error_class": type(exc).__name__,
        "at": _now(),
    }
    with _lock:
        entries = _errors.setdefault(key, [])
        entries.append(entry)
        del entries[:-_MAX_ERRORS_PER_FAMILY]
        if recovery:
            _recovery.update(recovery)


def record_init_failure(exc: BaseException) -> None:
    """Persistence initialization failed (foundation startup, fail closed).

    Every family shares one initialization (the foundation wires them
    together), so all of them report ``init-failed`` and the error is filed
    under ``initialization``.
    """
    _record_error(
        "initialization",
        exc,
        "initialization",
        recovery=dict.fromkeys(ALL_FAMILIES, RECOVERY_INIT_FAILED),
    )


def record_init_success() -> None:
    """Persistence initialization succeeded — the process's durable state is
    healthy from here. Prior init failures are history, not current state, so
    they stop being reported."""
    with _lock:
        _errors.pop("initialization", None)
        for family in ALL_FAMILIES:
            _recovery[family] = RECOVERY_OK


def record_write_failure(family: str, exc: BaseException) -> None:
    """An acknowledged write in ``family`` raised. The caller still raises its
    own typed error to its caller — this only makes the failure visible in
    health."""
    _record_error(family, exc, "write", recovery={family: RECOVERY_WRITE_FAILED})


def record_write_success(family: str) -> None:
    """An acknowledged write in ``family`` landed. Only a family that had
    failed before changes its recovery label — success after failure is the
    definition of ``recovered``; unbroken success stays ``ok``."""
    with _lock:
        if _recovery.get(family) == RECOVERY_WRITE_FAILED:
            _recovery[family] = RECOVERY_RECOVERED


@contextlib.contextmanager
def writing(family: str) -> Iterator[None]:
    """Witness one acknowledged-write region of a store family.

    An exception inside the region is recorded as that family's write failure
    and re-raised — recording never replaces the caller's own typed failure —
    and a clean exit records the acknowledgement.
    """
    try:
        yield
    except Exception as exc:
        record_write_failure(family, exc)
        raise
    record_write_success(family)


def error_report() -> dict[str, list[dict[str, Any]]]:
    """The recorded errors, newest last. ``/health`` copies this verbatim."""
    with _lock:
        return {key: list(entries) for key, entries in _errors.items()}


def recovery_report() -> dict[str, str]:
    """The per-family recovery state. ``/health`` copies this verbatim."""
    with _lock:
        return dict(_recovery)


def reset_for_tests() -> None:
    """Restore the fresh-process state. Tests only — production never resets
    a witness of what actually happened."""
    global _errors, _recovery
    with _lock:
        _errors = {}
        _recovery = dict.fromkeys(ALL_FAMILIES, RECOVERY_OK)
