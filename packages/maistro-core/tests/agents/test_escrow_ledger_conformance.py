"""The escrow-ledger billing identity contract, conformed.

The contract (module docstring of `maistro.protocols.escrow_ledger`) separates two
identity fields — `charge_key` (idempotency, EscrowAgreement-scoped, server-controlled)
and `request_id` (audit correlation, possibly client-influenced) — and fixes
the billable unit at the canonical EscrowAgreement. These tests are the executable half:
a *conforming reference adapter* must pass every rule, and deliberately broken
adapters must fail the specific rule they violate, so the suite cannot pass
vacuously.

The rules live here rather than in product code because nothing in `src`
drives them: an engine-side conformance runner no production path calls is
exactly the unevidenced surface this repo's dead-code gates exist to surface.
A downstream adapter (Stronghold's PostgreSQL ledger) ports these rules into
its own suite; the spec names them so the port is checkable.

The rules, named:

- `canonical-retry-charges-once` — reporting one EscrowAgreement's key twice is one
  charge. The engine's retries preserve the EscrowAgreement id, so this
  is the "canonical retries charge exactly once" guarantee.
- `client-request-id-cannot-collide` — two different EscrowAgreements whose audit
  `request_id` is the same client-reused value both charge. An adapter that
  dedupes on `request_id` fails here; that adapter is exactly the
  charge-suppression defect this contract exists to make unshippable.
- `unkeyed-charge-never-suppressed` — `charge_key=None` charges
  unconditionally, whatever the client's request id says. Work outside any
  canonical EscrowAgreement has no idempotency identity, and absence of one must bill,
  not skip.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from maistro.protocols import EscrowLedger
from maistro.protocols.escrow_ledger_impl import MemoryEscrowLedger

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("unit")]


# ---------------------------------------------------------------------------
# The conformance rules. Each probe asserts one rule; a violation raises
# AssertionError whose message starts with the rule's name.
# ---------------------------------------------------------------------------


def _charge(**overrides: Any) -> dict[str, Any]:
    """One charge request, shaped exactly as the engine sends it."""
    kwargs: dict[str, Any] = {
        "charge_key": "escrow-1",
        "request_id": "req-client-1",
        "org_id": "org-1",
        "team_id": "team-1",
        "user_id": "u-1",
        "model_used": "m-1",
        "provider": "",
        "input_tokens": 10,
        "output_tokens": 20,
    }
    kwargs.update(overrides)
    return kwargs


async def _probe_canonical_retry_charges_once(ledger: Any) -> None:
    first = await ledger.charge_usage(**_charge())
    second = await ledger.charge_usage(**_charge())
    assert len(ledger.rows) == 1, "canonical-retry-charges-once: retried report wrote twice"
    # The contract requires the *original* receipt on a retry, and the agent
    # persists both named fields into the Outcome — a matching amount is not
    # enough if the pricing version drifted.
    for field in ("charged_sats", "pricing_version"):
        assert second[field] == first[field], (
            "canonical-retry-charges-once: the retry returned a recomputed receipt, not "
            f"the original (receipt {field} changed: {first[field]!r} -> {second[field]!r})"
        )


async def _probe_client_request_id_cannot_collide(ledger: Any) -> None:
    await ledger.charge_usage(**_charge(charge_key="escrow-a", request_id="same-client-value"))
    await ledger.charge_usage(**_charge(charge_key="escrow-b", request_id="same-client-value"))
    keys = [row["charge_key"] for row in ledger.rows]
    assert keys == ["escrow-a", "escrow-b"], (
        "client-request-id-cannot-collide: the second EscrowAgreement's charge was dropped behind "
        f"a reused client request id (rows keyed {keys})"
    )


async def _probe_unkeyed_charge_never_suppressed(ledger: Any) -> None:
    await ledger.charge_usage(**_charge(charge_key=None, request_id="same-client-value"))
    await ledger.charge_usage(**_charge(charge_key=None, request_id="same-client-value"))
    assert len(ledger.rows) == 2, (
        "unkeyed-charge-never-suppressed: a charge with no canonical identity was "
        "suppressed (both attempts carried the same client request id)"
    )


#: Every rule a conforming adapter passes, with the probe that gives it teeth.
CONFORMANCE_RULES: tuple[tuple[str, Callable[[Any], Awaitable[None]]], ...] = (
    ("canonical-retry-charges-once", _probe_canonical_retry_charges_once),
    ("client-request-id-cannot-collide", _probe_client_request_id_cannot_collide),
    ("unkeyed-charge-never-suppressed", _probe_unkeyed_charge_never_suppressed),
)


async def run_escrow_ledger_conformance(make_ledger: Callable[[], Any]) -> list[str]:
    """Return the names of the rules `make_ledger()`'s adapter violates.

    Empty list means the adapter conforms to the billing identity contract.
    Each rule runs against a fresh ledger, so a violation in one rule cannot
    mask another.
    """
    violated: list[str] = []
    for name, probe in CONFORMANCE_RULES:
        try:
            await probe(make_ledger())
        except AssertionError as exc:
            message = str(exc)
            violated.append(message.split(":")[0] if message.startswith(name) else name)
    return violated


class TestAdapterConformance:
    async def test_the_reference_adapter_conforms(self) -> None:
        assert await run_escrow_ledger_conformance(MemoryEscrowLedger) == []

    async def test_a_ledger_that_dedupes_on_the_request_id_fails_named(self) -> None:
        """The charge-suppression defect, as an adapter: dedupe on the
        client's audit field. The suite must name the violated rule."""

        class DedupesOnRequestId(MemoryEscrowLedger):
            def __init__(self) -> None:
                super().__init__()
                self.seen_requests: dict[str, dict[str, Any]] = {}

            async def charge_usage(self, **kwargs: Any) -> dict[str, Any]:
                prior = self.seen_requests.get(kwargs["request_id"])
                if prior is not None:
                    return dict(prior)
                self.seen_requests[kwargs["request_id"]] = {
                    "charged_sats": 7,
                    "pricing_version": "v1",
                }
                return await super().charge_usage(**kwargs)

        # Two rules fail, and both are named. Deduping on request_id drops
        # the second keyed charge behind a reused client id, and it also
        # drops the second unkeyed charge — the unkeyed probe repeats one
        # client-chosen request id on purpose (AC-4: repeating it must
        # suppress nothing), so this adapter violates that rule too.
        assert await run_escrow_ledger_conformance(DedupesOnRequestId) == [
            "client-request-id-cannot-collide",
            "unkeyed-charge-never-suppressed",
        ]

    async def test_a_ledger_that_recomputes_a_retry_receipt_fails_named(self) -> None:
        """Dedupes on the charge key but re-mints the receipt on the retry —
        same amount, drifted pricing version, as after a redeploy with new
        pricing. The contract requires the original receipt, and the agent
        persists what it gets, so this must fail named."""

        class RecomputesRetryReceipt(MemoryEscrowLedger):
            async def charge_usage(self, **kwargs: Any) -> dict[str, Any]:
                rows_before = len(self.rows)
                receipt = await super().charge_usage(**kwargs)
                if len(self.rows) == rows_before:  # deduped: a retried report
                    return {**receipt, "pricing_version": "v2"}
                return receipt

        assert await run_escrow_ledger_conformance(RecomputesRetryReceipt) == [
            "canonical-retry-charges-once"
        ]

    async def test_a_ledger_that_suppresses_unkeyed_charges_fails_named(self) -> None:
        """The other forbidden direction: no canonical identity, no charge."""

        class SuppressesUnkeyed(MemoryEscrowLedger):
            async def charge_usage(self, **kwargs: Any) -> dict[str, Any]:
                if kwargs["charge_key"] is None:
                    return {"charged_sats": 0, "pricing_version": ""}
                return await super().charge_usage(**kwargs)

        assert await run_escrow_ledger_conformance(SuppressesUnkeyed) == [
            "unkeyed-charge-never-suppressed"
        ]

    @pytest.mark.ac("SPEC-081226-a66b/AC-1")
    async def test_a_ledger_missing_charge_usage_is_not_an_escrow_ledger(self) -> None:
        assert isinstance(MemoryEscrowLedger(), EscrowLedger)

        class NotALedger:
            pass

        assert not isinstance(NotALedger(), EscrowLedger)
