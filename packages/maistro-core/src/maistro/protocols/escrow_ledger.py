"""The escrow-ledger billing identity contract for the paid-work marketplace.

The escrow ledger bills spend in sats under an escrow-scoped idempotency key.

Implementations are concrete adapters (Stronghold's PostgreSQL ledger is the reference deployment); the persistence policy — schema, indexes, migrations — lives with the adapter, not here. The engine depends only on this method and the two-field identity contract documented in the module docstring and ADR-100826-c0e1.

**The billable unit is the escrow agreement.** Every governed admission creates a server-generated EscrowAgreement — the canonical agreement between customer and maestro. The Agreement is the only identity in that model that is always present at charge time, always server-controlled, and stable across retries: retrying a NodeRun creates a new Attempt while preserving the EscrowAgreement id (SPEC-081226-a66b), so an EscrowAgreement-scoped charge key collapses every retry of one unit of work to exactly one charge. The Attempt is therefore the retry boundary, not the billable unit — an Attempt adds no charge. Sub-Run billing (a per-Invocation split) belongs to the provider-quota ledger (#718), which already records canonical Invocations; this ledger deliberately does not mint a second, finer identity.

**`charge_key` is the idempotency field.** It names the billable unit: the canonical EscrowAgreement id. The uniqueness scope is ledger-wide — at most one charge row per key, for the whole ledger, not per org/team/session. Reporting the same key again is the same logical charge: record nothing new and return the original receipt. The key must be server-controlled; the engine passes the EscrowAgreement id from the ambient ExecutionContext and never a client-supplied value.

**`request_id` is the audit-correlation field.** It carries the request id in the ExecutionContext sense — the same value Outcome.request_id records — and it may be client-influenced (`X-Request-ID`). Implementations store it and index it for audit, non-uniquely, never dedupe on it, and never let it stand in for a charge key.

**An absent key must never suppress a charge.** Work can execute outside any canonical EscrowAgreement (a container seam that admits no EscrowAgreement). There the engine passes charge_key=None, and the implementation records the charge unconditionally. That is the safe direction, the same one ADR-083026-56ee chose for the per-turn key: a doubled charge in a rare transport retry is visible and refundable; a silently dropped charge is neither. The conformance suite in packages/maistro-core/tests/agents/test_coin_ledger_conformance.py rejects any adapter that dedupes on request_id or suppresses unkeyed charges.

**The receipt.** charge_usage returns a mapping carrying at least charged_sats: int and pricing_version: str. A retried report of an already-charged key returns the original receipt, so an Outcome written after a retry reports what the one charge cost rather than a second amount.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class EscrowLedger(Protocol):
    """Bills engine spend in sats under an escrow-scoped idempotency key.

    Implementations are concrete adapters (Stronghold's PostgreSQL ledger is the reference deployment); the persistence policy — schema, indexes, migrations — lives with the adapter, not here. The engine depends only on this method and the two-field identity contract documented in the module docstring and ADR-100826-c0e1.
    """

    async def charge_usage(
        self,
        *,
        charge_key: str | None,
        request_id: str,
        org_id: str,
        team_id: str,
        user_id: str,
        model_used: str,
        provider: str,
        input_tokens: int,
        output_tokens: int,
    ) -> dict[str, Any]:
        """Record one billable charge, at most once per `charge_key`.

        `charge_key` — the billable unit's server-controlled identity: the canonical EscrowAgreement id, or `None` when the work ran outside any EscrowAgreement. A repeated key is a retried report of one charge, not a second charge: record nothing new and return the original receipt. `None` is *not* dedupable — record the charge unconditionally, whatever the `request_id` says.

        `request_id` — audit correlation only. May be a client-supplied `X-Request-ID`; store it, index it non-uniquely, never dedupe on it.

        The remaining parameters describe what the charge was for; they are reportable dimensions, never identity.

        Returns a mapping with at least `charged_sats` (int) and `pricing_version` (str).
        """
        ...