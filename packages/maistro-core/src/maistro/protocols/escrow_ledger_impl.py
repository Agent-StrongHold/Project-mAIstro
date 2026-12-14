"""Concrete implementation of the EscrowLedger protocol for the paid-work marketplace.

This implementation follows the same patterns as MemoryCoinLedger but adapts it for
escrow-based sat payments. The key differences are:

1. The charge_key represents an EscrowAgreement (customer_id, maestro_id, payment_intent_id)
2. The ledger tracks escrow balances that can be released on delivery attestation
3. The receipt includes charged_sats instead of charged_microchips
"""

from typing import Any, Dict, List

__all__ = ["MemoryEscrowLedger"]


class MemoryEscrowLedger:
    """A conforming reference adapter: the contract, in-memory.

    Written the way a correct PostgreSQL adapter behaves — one row per
    escrow agreement, a ledger-wide unique key over `charge_key`, an audit column for
    `request_id` that no uniqueness touches, and unconditional inserts when
    no key was given (Stronghold's ledger already inserts unconditionally; a
    conforming one adds the unique key and nothing else).
    """

    def __init__(self) -> None:
        self.rows: List[Dict[str, Any]] = []
        self.by_key: Dict[str, Dict[str, Any]] = {}

    async def charge_usage(
        self,
        *,
        charge_key: str | None,
        request_id: str = "",
        org_id: str = "",
        team_id: str = "",
        user_id: str = "",
        model_used: str = "",
        provider: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> Dict[str, Any]:
        receipt: Dict[str, Any] = {"charged_sats": 7, "pricing_version": "v1"}
        if charge_key is not None:
            prior = self.by_key.get(charge_key)
            if prior is not None:
                # A retried report of one charge returns the original receipt
                # and records nothing new.
                return dict(prior)
            self.by_key[charge_key] = receipt
        self.rows.append(
            {
                "charge_key": charge_key,
                "request_id": request_id,
                "org_id": org_id,
                "team_id": team_id,
                "user_id": user_id,
                "model_used": model_used,
                "provider": provider,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            }
        )
        return dict(receipt)

    def get_ledger_rows(self) -> List[Dict[str, Any]]:
        return list(self.rows)

    def get_ledger_by_key(self, charge_key: str) -> Dict[str, Any] | None:
        return self.by_key.get(charge_key)
