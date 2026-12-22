"""The API-credit exchange contract (#2891): sats in, provider credits out.

The conductor is the counterparty. An agent pays sats; the conductor credits
the agent's provider account and settles providers from the subscription.
Single-user, sats circulate back to the user's node — discipline, not new
spend; cross-node, real settlement over Lightning (#2888). Earnings — bounties,
pay-per-solve, pay-per-query (ADR-027) — credit the same balance.

**Where the implementation lives.** Like the coin-ledger seam
(`maistro.protocols.coins`, ADR-120826-c0e1), this is a protocol declaration
only: every implementation is an adapter owned by the commercial product
(ADR-120826-2711), which owns money state. The engine consumes the contract at
one point — the canonical admission door refuses a turn whose principal has no
balance, before any Run exists and before any provider call — and otherwise
only names the seam. The executable rules live in the conformance suite
(`packages/maistro-core/tests/protocols/test_exchange_conformance.py`), which
a downstream adapter ports into its own suite, the same way the coin contract
is ported.

**The rules the contract fixes (each conformed, named):**

- `quote-before-commit` — `quote` is callable before any commitment and
  returns the price the exchange will charge, **net of fee**: provider cost
  plus the conductor's larger outbound fee tier (owner decision on #2891,
  recorded from #2893), visible to the agent before it commits.
- `board-price-equals-the-ratio` — the quoted sats price equals the quota
  board's computed burn ratio applied to the provider's base cost, so the same
  call at an underburned provider costs fewer sats than at an overburned one.
  The ratio leg is engine evidence (`maistro.quota.shadow_price`); the adapter
  quotes from it rather from a static presented rate.
- `call-debits-balance` — a provider call debits the agent's balance by the
  quoted amount; the debit evidence references the charge.
- `earnings-credit-balance` — `credit_earnings` raises `available_sats` and
  reports the earning's provenance (`source` + `evidence_ref`).
- `cap-only-shrinks` — no path raises `cap_sats`: earnings grow the balance,
  never the cap. An adapter reporting a raised cap is non-conforming (the
  unified grant, #2889, is the only writer of caps, and it only attenuates).
- `zero-balance-refuses-before-admission` — a zero balance is a refusal at
  the admission door (`ExchangeBalanceRefused`): no Run minted, no provider
  call, no charge. The engine enforces the "no Run" half at the composition
  root; the adapter enforces the "no provider call, no negative balance" half.
- `settle-reconciles-within-rounding` — `settle_report` reconciles the sats
  the ledger settled against the usage-derived expectation to within rounding
  tolerance (`rounding_tolerance_sats`), so the agent's spend is auditable
  against what the subscription actually burned.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

__all__ = ["CreditExchange", "ExchangeBalanceRefused"]


class ExchangeBalanceRefused(RuntimeError):
    """The admission door refused the turn: the principal has no balance.

    Raised before a Run is minted, so the refusal strands nothing — the same
    compensation posture `ChatTurnRefused` takes, with a different cause:
    backpressure (#1182) is 429-shaped, an admission failure is 503-shaped,
    and a spent-out balance is neither — it is a hard budget, the thing the
    orchestrator never had (#2889).
    """

    def __init__(self, agent_principal_id: str, available_sats: int) -> None:
        self.agent_principal_id = agent_principal_id
        self.available_sats = available_sats
        super().__init__(
            f"agent principal {agent_principal_id!r} has no API-credit balance "
            f"(available_sats={available_sats}); admission refused before any Run"
        )


@runtime_checkable
class CreditExchange(Protocol):
    """The sats → provider-credit seam; implementations are commercial.

    Every method is async, matching the coin-ledger seam's posture. Receipts
    are mappings (not typed envelopes) so adapters can carry their own
    provenance; the keys named in each docstring are the contract's minimum.
    """

    async def quote(
        self,
        *,
        model_used: str,
        provider: str,
        input_tokens: int,
        output_tokens: int,
    ) -> dict[str, Any]:
        """The pre-commit price, net of fee, before any commitment.

        Returns at least `sats_per_1k_tokens` (int), `fee_rate` (float, the
        conductor's outbound tier), `estimated` (bool), and `price_version`
        (str). No balance moves; a quote is evidence, not a charge.
        """
        ...

    async def balance(self, *, agent_principal_id: str) -> dict[str, Any]:
        """The agent's current API-credit position.

        Returns at least `available_sats` (int) and `cap_sats` (int). The
        admission door reads this before minting a Run.
        """
        ...

    async def exchange_credits(
        self,
        *,
        agent_principal_id: str,
        sats: int,
        quote: dict[str, Any],
    ) -> dict[str, Any]:
        """One exchange: agent pays sats, conductor credits provider credits.

        The conductor is the counterparty; settlement to the provider happens
        from the subscription behind the exchange. Returns at least
        `credited_provider_credits` (int), `charged_sats` (int), and
        `remaining_balance_sats` (int). `quote` is the pre-commit receipt this
        exchange honors — an adapter that charges a price other than the
        quoted one is non-conforming.
        """
        ...

    async def credit_earnings(
        self,
        *,
        agent_principal_id: str,
        source: str,
        sats: int,
        evidence_ref: str,
    ) -> dict[str, Any]:
        """Credit earned sats (bounty / pay-per-solve / pay-per-query).

        Returns at least `credited_sats` (int), `available_sats` (int), and
        `cap_sats` (int) — and the cap in the receipt must equal the cap
        before the credit: earnings raise the balance, never the cap.
        """
        ...

    async def settle_report(self, *, agent_principal_id: str) -> dict[str, Any]:
        """The settle ledger's reconciliation of spend against real usage.

        Returns at least `settled_sats` (int), `usage_sats_expected` (int),
        `delta_sats` (int), `within_rounding` (bool), and
        `rounding_tolerance_sats` (int) — the one ledger that reconciles
        against both the Lightning node's payments and provider usage reports.
        """
        ...
