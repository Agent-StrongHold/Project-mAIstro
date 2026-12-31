"""PostgreSQL quota admission and settlement for canonical Invocations."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from decimal import ROUND_CEILING, Decimal
from typing import Any

from maistro.capabilities.binding import Binding
from maistro.capabilities.invocation import Invocation, InvocationStatus
from maistro.quota.invocation_quota import (
    EstimateResolver,
    InvocationQuotaDenied,
    Outcome,
    QuotaBalance,
    QuotaBudget,
    QuotaEvidenceConflict,
    QuotaObservation,
    is_agent_ledger_budget,
    require_amount,
)

_LOCK_KEY = 0x6D616973_71756F74  # "maisquot"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS invocation_quota_budgets (
    budget_id TEXT PRIMARY KEY, definition JSONB NOT NULL
);
CREATE TABLE IF NOT EXISTS invocation_quota_reservations (
    invocation_id TEXT PRIMARY KEY, identity JSONB NOT NULL,
    state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT -1
);
CREATE TABLE IF NOT EXISTS invocation_quota_allocations (
    invocation_id TEXT NOT NULL REFERENCES invocation_quota_reservations(invocation_id),
    budget_id TEXT NOT NULL REFERENCES invocation_quota_budgets(budget_id),
    maximum BIGINT NOT NULL, held BIGINT NOT NULL, spent BIGINT NOT NULL DEFAULT 0,
    measured BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (invocation_id, budget_id)
);
CREATE INDEX IF NOT EXISTS idx_invocation_quota_alloc_budget
    ON invocation_quota_allocations (budget_id);
CREATE TABLE IF NOT EXISTS invocation_quota_evidence (
    invocation_id TEXT NOT NULL REFERENCES invocation_quota_reservations(invocation_id),
    revision INTEGER NOT NULL CHECK (revision >= 0),
    evidence_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    PRIMARY KEY (invocation_id, revision),
    UNIQUE (invocation_id, evidence_id)
);
"""


#: No budget registered anywhere means quota admission is not configured, and
#: an unconfigured door admits. Only a *populated* budget table that covers
#: nothing applicable to this call is a policy gap worth refusing.
#:
#: The two were conflated, and the consequence was severe: `create_container`
#: registers no `QuotaBudget` and the migration creates the table empty, so
#: every PostgreSQL or file-backed SQLite deployment refused its first governed
#: effect after upgrading -- model, Jira, Airtable and harness alike -- with
#: `missing applicable quota policy`, and kept refusing until someone performed
#: an undocumented post-construction registration (Codex, #1362).
_UNCONFIGURED = ""
_NO_APPLICABLE_POLICY = "missing applicable quota policy"


def _admission_reason(budgets: list[QuotaBudget], applicable: list[QuotaBudget]) -> str:
    """Why this call is refused before any budget is checked, or ``""``."""

    if applicable:
        return _UNCONFIGURED
    return _UNCONFIGURED if not budgets else _NO_APPLICABLE_POLICY


class PgInvocationQuota:
    """Database-serialized quota collaborator at the Invocation boundary."""

    def __init__(
        self,
        pool: Any,
        *,
        estimate: EstimateResolver,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._pool = pool
        self._estimate = estimate
        self._clock = clock

    async def ensure_schema(self) -> None:
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(_SCHEMA)

    async def register_budget(self, budget: QuotaBudget) -> None:
        definition = json.dumps(budget.__dict__, sort_keys=True)
        # Bind serialized JSON as text before PostgreSQL parses it. Production
        # pools install a json.dumps JSONB codec; binding JSON text directly as
        # jsonb would encode it again, breaking immutable/replay comparisons.
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """INSERT INTO invocation_quota_budgets (budget_id, definition)
                   VALUES ($1, $2::text::jsonb)
                   ON CONFLICT (budget_id) DO NOTHING""",
                budget.budget_id,
                definition,
            )
            row = await conn.fetchrow(
                "SELECT definition::text FROM invocation_quota_budgets WHERE budget_id=$1",
                budget.budget_id,
            )
            if row is None or json.loads(row[0]) != json.loads(definition):
                raise QuotaEvidenceConflict("budget identity is immutable")

    async def reserve(self, invocation: Invocation, binding: Binding) -> None:
        estimate = await self._estimate(invocation, binding)
        identity = _reservation_identity(invocation, binding, estimate)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            if await _already_reserved(conn, invocation.invocation_id, identity):
                return

            budgets, applicable = await self._applicable_budgets(
                conn, invocation, binding, estimate
            )
            reason, allocations = await _hold_against(conn, budgets, applicable, estimate)
            await _write_reservation(conn, invocation.invocation_id, identity, reason, allocations)
        if reason:
            raise InvocationQuotaDenied(reason)

    async def _applicable_budgets(
        self, conn: Any, invocation: Invocation, binding: Binding, estimate: Any
    ) -> tuple[list[QuotaBudget], list[QuotaBudget]]:
        """Every registered budget, and the subset governing this Invocation.

        Both, because an empty registry and a registry that covers nothing
        applicable are different situations with different answers.
        """

        now = self._clock()
        if not math.isfinite(now):
            raise ValueError("invalid admission clock")
        rows = await conn.fetch("SELECT budget_id, definition FROM invocation_quota_budgets")
        budgets = [
            budget
            for row in rows
            if not is_agent_ledger_budget(budget := QuotaBudget(**_json_value(row["definition"])))
        ]
        return budgets, [
            budget
            for budget in budgets
            if _budget_applies(
                budget,
                now=now,
                provider_name=invocation.binding.provider_name,
                workspace_id=binding.workspace_id,
                principal_id=estimate.principal_id,
                capability=binding.capability,
            )
        ]

    async def observe(self, invocation: Invocation) -> None:
        """Record the absolute terminal fact, including partial usage facts."""
        if invocation.status in {InvocationStatus.CREATED, InvocationStatus.RUNNING}:
            return
        outcome: Outcome = (
            "not_applied"
            if invocation.status is InvocationStatus.FAILED
            else "completed"
            if invocation.status is InvocationStatus.COMPLETED
            else "unknown"
        )
        tokens: int | None = None
        micro_usd: int | None = None
        usage = invocation.usage
        if outcome == "completed" and usage is not None:
            if usage.units == "tokens":
                require_amount(usage.input_units, "input_units")
                require_amount(usage.output_units, "output_units")
                tokens = usage.input_units + usage.output_units
                require_amount(tokens, "tokens")
            if usage.cost_cents is not None:
                cents = Decimal(str(usage.cost_cents))
                if not cents.is_finite() or cents < 0:
                    raise ValueError("cost must be finite and nonnegative")
                micro_usd = int((cents * 10_000).to_integral_value(rounding=ROUND_CEILING))
                require_amount(micro_usd, "micro_usd")
        await self._apply(
            QuotaObservation(
                invocation_id=invocation.invocation_id,
                provider_name=invocation.binding.provider_name,
                evidence_id="canonical-terminal",
                revision=0,
                outcome=outcome,
                tokens=tokens,
                micro_usd=micro_usd,
            ),
            missing_ok=invocation.status is InvocationStatus.FAILED,
        )

    async def reconcile(self, observation: QuotaObservation) -> None:
        """Apply trusted absolute provider evidence without replaying an effect."""
        if observation.revision == 0:
            raise ValueError("revision zero is reserved for canonical terminal evidence")
        await self._apply(observation, missing_ok=False)

    async def _apply(self, observation: QuotaObservation, *, missing_ok: bool) -> None:
        payload = json.dumps(observation.payload(), sort_keys=True)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            reservation = await _settling_reservation(conn, observation, missing_ok=missing_ok)
            if reservation is None:
                return
            if await _record_evidence(conn, observation, payload):
                return
            if observation.revision < int(reservation["revision"]):
                return
            _refuse_unknown_over_confirmed(observation, reservation)

            pending = await _settle_allocations(
                conn, observation, reservation_state=str(reservation["state"])
            )
            await conn.execute(
                "UPDATE invocation_quota_reservations SET state=$1, revision=$2 "
                "WHERE invocation_id=$3",
                _settled_state(observation.outcome, pending=pending),
                observation.revision,
                observation.invocation_id,
            )

    async def balance(self, budget_id: str) -> QuotaBalance:
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT definition::text FROM invocation_quota_budgets WHERE budget_id=$1",
                budget_id,
            )
            if row is None:
                raise KeyError(budget_id)
            budget = QuotaBudget(**json.loads(row[0]))
            rows = await conn.fetch(
                "SELECT spent, held FROM invocation_quota_allocations WHERE budget_id=$1",
                budget_id,
            )
        return QuotaBalance(
            budget.budget_id,
            budget.limit - budget.reserve,
            budget.opening_spend + sum(int(item["spent"]) for item in rows),
            sum(int(item["held"]) for item in rows),
        )

    async def reservation_state(self, hold_id: str) -> str | None:
        """Return the durable state of one agent hold, if it exists."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT state FROM invocation_quota_reservations WHERE invocation_id=$1",
                hold_id,
            )
        return None if row is None else str(row["state"])

    async def hold(
        self,
        *,
        budget: QuotaBudget,
        hold_id: str,
        amount: int,
        ceiling: int | None = None,
    ) -> None:
        """Reserve ``amount`` against one agent budget before the effect runs."""
        require_amount(amount, "amount")
        if ceiling is not None:
            require_amount(ceiling, "ceiling")
        await self.register_budget(budget)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            existing = await conn.fetchrow(
                "SELECT state FROM invocation_quota_reservations WHERE invocation_id=$1",
                hold_id,
            )
            if existing is not None and existing["state"] in {"held", "settled"}:
                return
            rows = await conn.fetch(
                "SELECT spent, held FROM invocation_quota_allocations WHERE budget_id=$1",
                budget.budget_id,
            )
            spent = budget.opening_spend + sum(int(item["spent"]) for item in rows)
            held = sum(int(item["held"]) for item in rows)
            limit = budget.limit - budget.reserve if ceiling is None else ceiling
            if spent + held + amount > limit:
                raise InvocationQuotaDenied(f"budget {budget.budget_id!r} cannot hold {amount}")
            identity = json.dumps({"budget_id": budget.budget_id, "amount": amount}, sort_keys=True)
            if existing is None:
                await conn.execute(
                    """INSERT INTO invocation_quota_reservations
                       (invocation_id, identity, state, reason, revision)
                       VALUES ($1, $2::text::jsonb, 'held', '', 0)""",
                    hold_id,
                    identity,
                )
                await conn.execute(
                    """INSERT INTO invocation_quota_allocations
                       (invocation_id, budget_id, maximum, held, spent, measured)
                       VALUES ($1, $2, $3, $3, 0, FALSE)""",
                    hold_id,
                    budget.budget_id,
                    amount,
                )
                return
            await conn.execute(
                "UPDATE invocation_quota_reservations "
                "SET state='held', identity=$2::text::jsonb, reason='', revision=0 "
                "WHERE invocation_id=$1",
                hold_id,
                identity,
            )
            await conn.execute(
                "UPDATE invocation_quota_allocations "
                "SET maximum=$2, held=$2, spent=0, measured=FALSE WHERE invocation_id=$1",
                hold_id,
                amount,
            )

    async def settle(self, hold_id: str, amount: int | None = None) -> None:
        """Turn one held agent reservation into recorded spend."""
        if amount is not None:
            require_amount(amount, "amount")
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            row = await conn.fetchrow(
                "SELECT state FROM invocation_quota_reservations WHERE invocation_id=$1",
                hold_id,
            )
            if row is None or row["state"] == "settled":
                return
            if amount is None:
                await conn.execute(
                    "UPDATE invocation_quota_allocations "
                    "SET spent=held, held=0, measured=TRUE WHERE invocation_id=$1",
                    hold_id,
                )
            else:
                await conn.execute(
                    "UPDATE invocation_quota_allocations "
                    "SET spent=$2, held=0, measured=TRUE WHERE invocation_id=$1",
                    hold_id,
                    amount,
                )
            await conn.execute(
                "UPDATE invocation_quota_reservations SET state='settled', revision=1 "
                "WHERE invocation_id=$1",
                hold_id,
            )

    async def release(self, hold_id: str) -> None:
        """Drop one held agent reservation that will not dispatch."""
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            row = await conn.fetchrow(
                "SELECT state FROM invocation_quota_reservations WHERE invocation_id=$1",
                hold_id,
            )
            if row is None or row["state"] != "held":
                return
            await conn.execute(
                "UPDATE invocation_quota_allocations SET held=0 WHERE invocation_id=$1",
                hold_id,
            )
            await conn.execute(
                "UPDATE invocation_quota_reservations SET state='released', revision=1 "
                "WHERE invocation_id=$1",
                hold_id,
            )

    async def charge(self, *, budget: QuotaBudget, charge_id: str, amount: int) -> None:
        """Record completed spend that admission did not hold."""
        require_amount(amount, "amount")
        await self.register_budget(budget)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            existing = await conn.fetchrow(
                "SELECT state FROM invocation_quota_reservations WHERE invocation_id=$1",
                charge_id,
            )
            if existing is not None:
                return
            await conn.execute(
                """INSERT INTO invocation_quota_reservations
                   (invocation_id, identity, state, reason, revision)
                   VALUES ($1, $2::text::jsonb, 'settled', '', 1)""",
                charge_id,
                json.dumps({"budget_id": budget.budget_id, "amount": amount}, sort_keys=True),
            )
            await conn.execute(
                """INSERT INTO invocation_quota_allocations
                   (invocation_id, budget_id, maximum, held, spent, measured)
                   VALUES ($1, $2, $3, 0, $3, TRUE)""",
                charge_id,
                budget.budget_id,
                amount,
            )


def _reservation_identity(
    invocation: Invocation, binding: Binding, estimate: Any
) -> dict[str, Any]:
    """What this reservation is *for*; a second call that differs is a reuse."""

    return {
        "workspace_id": binding.workspace_id,
        "principal_id": estimate.principal_id,
        "provider_name": invocation.binding.provider_name,
        "capability": binding.capability,
        "run_id": invocation.run_id,
        "node_run_id": invocation.node_run_id,
        "attempt_id": invocation.attempt_id,
        "binding_id": binding.binding_id,
        "effect_key": invocation.effect_key,
        "tokens": estimate.tokens,
        "micro_usd": estimate.micro_usd,
    }


async def _already_reserved(conn: Any, invocation_id: str, identity: dict[str, Any]) -> bool:
    """True when a prior reservation already answers this call.

    The same Invocation reserving twice is a replay, not a second admission:
    it must find its own identity, and a denial stays denied rather than being
    re-decided against a budget that may since have freed up.
    """

    existing = await conn.fetchrow(
        "SELECT identity, state, reason FROM invocation_quota_reservations WHERE invocation_id=$1",
        invocation_id,
    )
    if existing is None:
        return False
    if _json_value(existing["identity"]) != identity:
        raise QuotaEvidenceConflict("Invocation quota identity was reused")
    if existing["state"] == "denied":
        raise InvocationQuotaDenied(existing["reason"])
    return True


def _budget_applies(
    budget: QuotaBudget,
    *,
    now: float,
    provider_name: str,
    workspace_id: str | None,
    principal_id: str | None,
    capability: str,
) -> bool:
    """Whether one budget governs this Invocation. ``None`` on a budget field
    means "any", so an unscoped budget applies to everything in its period."""

    if not budget.period_start <= now < budget.period_end:
        return False
    return (
        (budget.provider_name is None or budget.provider_name == provider_name)
        and (budget.workspace_id is None or budget.workspace_id == workspace_id)
        and (budget.principal_id is None or budget.principal_id == principal_id)
        and (budget.capability is None or budget.capability == capability)
    )


async def _hold_against(
    conn: Any, budgets: list[QuotaBudget], applicable: list[QuotaBudget], estimate: Any
) -> tuple[str, list[tuple[str, int, int]]]:
    """The holds this Invocation may take, or the first reason it may not.

    Holds the estimate's *upper bound*, not its point estimate: admission has
    to be safe against the worst outcome the call can still produce, and
    settlement lowers the hold to measured usage afterwards.
    """

    reason = _admission_reason(budgets, applicable)
    if reason or not applicable:
        return reason, []
    allocations: list[tuple[str, int, int]] = []
    for budget in applicable:
        maximum = estimate.maximum(budget.unit)
        if maximum is None:
            return f"missing upper bound for budget {budget.budget_id}", []
        row = await conn.fetchrow(
            """SELECT COALESCE(SUM(spent), 0) AS spent, COALESCE(SUM(held), 0) AS held
               FROM invocation_quota_allocations WHERE budget_id=$1""",
            budget.budget_id,
        )
        # `opening_spend` is verified prior/ambient spend inside this period,
        # and SQLite has always counted it. PostgreSQL did not, so a budget with
        # limit 100 and opening spend 90 reported 100 available and admitted a
        # 20-unit request against the 10 that actually remained -- a configured
        # budget exceeded by up to its whole opening balance (Codex, #1362).
        available = (
            budget.limit
            - budget.reserve
            - budget.opening_spend
            - int(row["spent"])
            - int(row["held"])
        )
        if maximum > available:
            return f"quota exhausted for budget {budget.budget_id}", []
        allocations.append((budget.budget_id, maximum, maximum))
    return "", allocations


async def _write_reservation(
    conn: Any,
    invocation_id: str,
    identity: dict[str, Any],
    reason: str,
    allocations: list[tuple[str, int, int]],
) -> None:
    """Record the admission decision; a denial is recorded, never just raised."""

    await conn.execute(
        """INSERT INTO invocation_quota_reservations
           (invocation_id, identity, state, reason) VALUES ($1,$2::text::jsonb,$3,$4)""",
        invocation_id,
        json.dumps(identity, sort_keys=True),
        "denied" if reason else "held",
        reason,
    )
    if reason:
        return
    for budget_id, maximum, held in allocations:
        await conn.execute(
            """INSERT INTO invocation_quota_allocations
               (invocation_id, budget_id, maximum, held) VALUES ($1,$2,$3,$4)""",
            invocation_id,
            budget_id,
            maximum,
            held,
        )


async def _settling_reservation(
    conn: Any, observation: QuotaObservation, *, missing_ok: bool
) -> Any:
    """The locked reservation this evidence settles, or ``None`` to stop.

    ``None`` means the caller should return without settling: either there is
    nothing reserved and the caller tolerates that, or the reservation was
    denied and the evidence correctly says the provider was never dispatched.
    """

    reservation = await conn.fetchrow(
        "SELECT * FROM invocation_quota_reservations WHERE invocation_id=$1 FOR UPDATE",
        observation.invocation_id,
    )
    if reservation is None:
        if missing_ok:
            return None
        raise KeyError(f"unreserved Invocation {observation.invocation_id}: reconcile coverage")
    identity = _json_value(reservation["identity"])
    if identity["provider_name"] != observation.provider_name:
        raise QuotaEvidenceConflict("provider evidence does not match Invocation")
    if reservation["state"] == "denied":
        if observation.outcome != "not_applied":
            raise QuotaEvidenceConflict("denied Invocation has no provider dispatch")
        return None
    return reservation


async def _record_evidence(conn: Any, observation: QuotaObservation, payload: str) -> bool:
    """Insert this evidence, or report that it was already recorded.

    Returns ``True`` when the same evidence is already stored, so settlement is
    a replay and must not be folded a second time. Different bytes under a
    revision or evidence id already used is a conflict, not an update.
    """

    prior = await conn.fetch(
        "SELECT payload::text AS payload FROM invocation_quota_evidence "
        "WHERE invocation_id=$1 AND (revision=$2 OR evidence_id=$3)",
        observation.invocation_id,
        observation.revision,
        observation.evidence_id,
    )
    if prior:
        if any(json.loads(row["payload"]) != json.loads(payload) for row in prior):
            raise QuotaEvidenceConflict("evidence identity/revision was reused")
        return True
    await conn.execute(
        "INSERT INTO invocation_quota_evidence "
        "(invocation_id, revision, evidence_id, payload) VALUES ($1,$2,$3,$4::text::jsonb)",
        observation.invocation_id,
        observation.revision,
        observation.evidence_id,
        payload,
    )
    return False


def _refuse_unknown_over_confirmed(observation: QuotaObservation, reservation: Any) -> None:
    """An inconclusive outcome may not overwrite a settled one."""

    if observation.outcome == "unknown" and reservation["state"] in {
        "settled",
        "released",
        "pending_usage",
    }:
        raise QuotaEvidenceConflict("unknown cannot replace a confirmed provider outcome")


async def _settle_allocations(
    conn: Any, observation: QuotaObservation, *, reservation_state: str
) -> bool:
    """Lower each hold to measured usage; report whether any stays unmeasured."""

    allocations = await conn.fetch(
        "SELECT a.budget_id, a.maximum, a.measured, b.definition "
        "FROM invocation_quota_allocations a "
        "JOIN invocation_quota_budgets b USING (budget_id) "
        "WHERE a.invocation_id=$1",
        observation.invocation_id,
    )
    retracts_a_release = reservation_state == "released" and observation.outcome == "completed"
    pending = False
    for allocation in allocations:
        unit = _json_value(allocation["definition"])["unit"]
        actual = observation.actual(unit)
        if actual is None:
            if retracts_a_release:
                # Newer evidence says the provider *was* dispatched after all,
                # and the release that zeroed this allocation went with the
                # not-applied proof it is retracting. Without restoring the
                # hold, a real but unmeasured call would settle consuming no
                # quota at all. SQLite has always done this; PostgreSQL kept
                # the released zeros and marked the reservation settled
                # (Codex, #1362).
                await conn.execute(
                    "UPDATE invocation_quota_allocations "
                    "SET spent=0, held=maximum, measured=FALSE "
                    "WHERE invocation_id=$1 AND budget_id=$2",
                    observation.invocation_id,
                    allocation["budget_id"],
                )
                pending = True
            else:
                # A same-outcome partial correction keeps the dimensions it
                # has already measured.
                pending = pending or not bool(allocation["measured"])
            continue
        require_amount(actual, f"{unit} usage")
        await conn.execute(
            "UPDATE invocation_quota_allocations "
            "SET held=0, spent=$1, measured=TRUE "
            "WHERE invocation_id=$2 AND budget_id=$3",
            actual,
            observation.invocation_id,
            allocation["budget_id"],
        )
    return pending


def _settled_state(outcome: Outcome, *, pending: bool) -> str:
    """The reservation state this outcome leaves behind."""

    if outcome == "not_applied":
        return "released"
    if outcome == "unknown":
        return "unknown"
    return "pending_usage" if pending else "settled"


def _json_value(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


__all__ = ["PgInvocationQuota"]
