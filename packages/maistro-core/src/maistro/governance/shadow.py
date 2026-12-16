"""Swallow-exceptions shadow-mode comparison harness (SPEC-121626-52fd @AC-15).

Allows candidate routing, policy, or pack logic to observe live decisions
side-by-side without ever disrupting the live path: candidate failures,
comparator failures, serialization issues, and storage errors are swallowed
and recorded honestly for trailing agreement statistics.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

logger = logging.getLogger("maistro.governance.shadow")

_T = TypeVar("_T")


@dataclass(frozen=True)
class ShadowSample:
    """One recorded comparison between live and shadowed candidate behavior."""

    ts: datetime
    point: str
    input_hash: str
    live: Any
    candidate: Any
    agree: bool
    candidate_error: str | None = None


@dataclass(frozen=True)
class ShadowAgreementStats:
    """Trailing agreement window statistics for one shadowed decision point."""

    point: str
    total: int
    agree: int
    rate: float
    candidate_errors: int
    ready_for_cutover: bool


def _canonical_hash(value: Any) -> str:
    try:
        serialized = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    except Exception:
        serialized = repr(value)
    return f"sha256:{hashlib.sha256(serialized.encode('utf-8')).hexdigest()}"


def _safe_json_dumps(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, default=str)
    except Exception:
        return json.dumps(repr(value))


def _safe_json_loads(raw: str) -> Any:
    try:
        return json.loads(raw)
    except Exception:
        return raw


def _normalize_utc(dt: datetime | None) -> datetime:
    effective = dt if dt is not None else datetime.now(UTC)
    if effective.tzinfo is None:
        return effective.replace(tzinfo=UTC)
    return effective


def _tally_window_samples(
    samples: Sequence[ShadowSample],
    *,
    cutoff: datetime,
    effective_now: datetime,
) -> tuple[int, int, int]:
    total = 0
    agree = 0
    candidate_errors = 0
    for sample in samples:
        if not (cutoff <= sample.ts <= effective_now):
            continue
        total += 1
        if sample.agree:
            agree += 1
        if sample.candidate_error is not None:
            candidate_errors += 1
    return total, agree, candidate_errors


class ShadowRecorder:
    """In-memory or SQLite-backed shadow recorder with a swallow-exceptions contract."""

    def __init__(self, *, db_path: Path | str | None = None) -> None:
        self._samples: list[ShadowSample] = []
        self._db_path = Path(db_path) if db_path is not None else None
        self._conn: sqlite3.Connection | None = None
        if self._db_path is not None:
            self._init_sqlite(self._db_path)

    def _init_sqlite(self, db_path: Path) -> None:
        # SECURITY-REVIEW: Parameterized SQLite persistence only; failures are
        # caught and degraded safely so shadow telemetry never disrupts live code.
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS shadow_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    point TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    live_json TEXT NOT NULL,
                    candidate_json TEXT NOT NULL,
                    agree INTEGER NOT NULL,
                    candidate_error TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_shadow_samples_point_ts
                ON shadow_samples (point, ts)
                """
            )
            conn.commit()
            self._conn = conn
        except Exception:
            logger.warning("ShadowRecorder failed to initialize SQLite backend", exc_info=True)
            self._conn = None

    def close(self) -> None:
        """Close the optional SQLite connection if open."""
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                logger.warning("ShadowRecorder failed to close SQLite connection", exc_info=True)
            finally:
                self._conn = None

    def __enter__(self) -> ShadowRecorder:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _persist_sample(self, sample: ShadowSample) -> None:
        self._samples.append(sample)
        if self._conn is None:
            return
        try:
            self._conn.execute(
                """
                INSERT INTO shadow_samples (
                    ts, point, input_hash, live_json, candidate_json, agree, candidate_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sample.ts.astimezone(UTC).isoformat(),
                    sample.point,
                    sample.input_hash,
                    _safe_json_dumps(sample.live),
                    _safe_json_dumps(sample.candidate),
                    1 if sample.agree else 0,
                    sample.candidate_error,
                ),
            )
            self._conn.commit()
        except Exception:
            logger.warning("ShadowRecorder SQLite insert failed; swallowed", exc_info=True)

    def record(
        self,
        point: str,
        *,
        input_data: Any,
        live: Any,
        candidate: Any = None,
        candidate_fn: Callable[[], Any] | None = None,
        comparator: Callable[[Any, Any], bool] | None = None,
        now: datetime | None = None,
    ) -> ShadowSample | None:
        """Record one shadow comparison; NEVER raises into the live execution path."""
        try:
            effective_now = now if now is not None else datetime.now(UTC)
            if effective_now.tzinfo is None:
                effective_now = effective_now.replace(tzinfo=UTC)

            candidate_value = candidate
            candidate_error: str | None = None
            if candidate_fn is not None:
                try:
                    candidate_value = candidate_fn()
                except Exception as exc:
                    candidate_value = None
                    candidate_error = f"{type(exc).__name__}: {exc}"

            if candidate_error is not None:
                agree = False
            elif comparator is not None:
                try:
                    agree = bool(comparator(live, candidate_value))
                except Exception as exc:
                    agree = False
                    candidate_error = f"comparator:{type(exc).__name__}: {exc}"
            else:
                try:
                    agree = bool(live == candidate_value)
                except Exception as exc:
                    agree = False
                    candidate_error = f"equality:{type(exc).__name__}: {exc}"

            sample = ShadowSample(
                ts=effective_now,
                point=str(point),
                input_hash=_canonical_hash(input_data),
                live=live,
                candidate=candidate_value,
                agree=agree,
                candidate_error=candidate_error,
            )
            self._persist_sample(sample)
            return sample
        except Exception:
            logger.warning("ShadowRecorder.record swallowed unexpected error", exc_info=True)
            return None

    def observe(
        self,
        point: str,
        *,
        input_data: Any,
        live_fn: Callable[[], _T],
        candidate_fn: Callable[[], Any],
        comparator: Callable[[Any, Any], bool] | None = None,
        now: datetime | None = None,
    ) -> _T:
        """Execute *live_fn*, shadow-compare *candidate_fn*, and return the live result."""
        live_result = live_fn()
        self.record(
            point,
            input_data=input_data,
            live=live_result,
            candidate_fn=candidate_fn,
            comparator=comparator,
            now=now,
        )
        return live_result

    def samples(self, point: str | None = None) -> tuple[ShadowSample, ...]:
        """Return recorded samples (from SQLite when configured, else memory)."""
        if self._conn is not None:
            try:
                if point is None:
                    rows = self._conn.execute(
                        "SELECT ts, point, input_hash, live_json, candidate_json, agree, "
                        "candidate_error FROM shadow_samples ORDER BY id ASC"
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        "SELECT ts, point, input_hash, live_json, candidate_json, agree, "
                        "candidate_error FROM shadow_samples WHERE point = ? ORDER BY id ASC",
                        (point,),
                    ).fetchall()
                return tuple(
                    ShadowSample(
                        ts=datetime.fromisoformat(str(row[0])),
                        point=str(row[1]),
                        input_hash=str(row[2]),
                        live=_safe_json_loads(str(row[3])),
                        candidate=_safe_json_loads(str(row[4])),
                        agree=bool(row[5]),
                        candidate_error=str(row[6]) if row[6] is not None else None,
                    )
                    for row in rows
                )
            except Exception:
                logger.warning(
                    "ShadowRecorder SQLite read failed; falling back to memory", exc_info=True
                )
        if point is None:
            return tuple(self._samples)
        return tuple(sample for sample in self._samples if sample.point == point)

    def agreement_stats(
        self,
        point: str,
        *,
        window_s: float = 86400.0,
        min_samples: int = 10,
        min_agreement_rate: float = 0.95,
        now: datetime | None = None,
    ) -> ShadowAgreementStats:
        """Compute trailing agreement stats over *window_s* for cutover readiness."""
        effective_now = _normalize_utc(now)
        cutoff = effective_now - timedelta(seconds=max(0.0, window_s))
        total, agree, candidate_errors = _tally_window_samples(
            self.samples(point),
            cutoff=cutoff,
            effective_now=effective_now,
        )
        rate = (agree / total) if total > 0 else 0.0
        ready = total >= min_samples and candidate_errors == 0 and rate >= min_agreement_rate
        return ShadowAgreementStats(
            point=point,
            total=total,
            agree=agree,
            rate=rate,
            candidate_errors=candidate_errors,
            ready_for_cutover=ready,
        )


__all__ = [
    "ShadowAgreementStats",
    "ShadowRecorder",
    "ShadowSample",
]
