"""Boundary tests for the maistro.referral public surface (#2718).

Pins the structural contracts that outlive the evaluator: the published
surface resolves, every export is annotated, and the featureset owns no
execution lifecycle — qualification is a pure evaluator beside the canonical
``Goal -> Graph -> Run -> NodeRun -> Attempt`` spine, never a scheduler on it.
"""

from __future__ import annotations

import enum
import inspect
from typing import Any

import pytest

import maistro.referral

pytestmark = [
    pytest.mark.contract("boundary"),
    pytest.mark.scope("unit"),
]


def test_every_exported_name_resolves() -> None:
    """__all__ is a contract, not decoration: each name must resolve."""
    exported: list[str] = list(maistro.referral.__all__)

    assert exported, "an empty __all__ publishes nothing"
    for name in exported:
        assert hasattr(maistro.referral, name), f"__all__ names missing {name!r}"


def test_exported_callers_are_annotated() -> None:
    """Public predicates carry return annotations (strict-typed surface)."""
    for name in maistro.referral.__all__:
        obj: Any = getattr(maistro.referral, name)
        if not callable(obj):
            continue
        try:
            signature = inspect.signature(obj)
        except ValueError:
            # Builtin-shaped types (e.g. the invariant error class) expose no
            # Python signature; their annotation contract is mypy --strict.
            continue
        assert signature.return_annotation is not inspect.Signature.empty


def test_the_featureset_declares_no_execution_lifecycle() -> None:
    """No referral export is an Enum: the referral lane owns no lifecycle.

    Canonical execution is the Goal -> Graph -> Run -> NodeRun -> Attempt
    spine. An eligibility evaluator that ships its own state enum would be a
    competing execution owner in waiting; this fails the day one appears.
    """
    for name in maistro.referral.__all__:
        obj = getattr(maistro.referral, name)
        assert not (isinstance(obj, type) and issubclass(obj, enum.Enum)), (
            f"{name!r} is an Enum: the referral lane must not declare a lifecycle"
        )


def test_the_decision_is_a_frozen_value_fit_for_audit_storage() -> None:
    """Audit evidence is immutable: the verdict cannot be rewritten in place."""
    from datetime import UTC, datetime

    from maistro.referral import (
        PAYMENT_SETTLED,
        BillingEvent,
        evaluate_referral_qualification,
    )

    moment = datetime(2026, 1, 1, tzinfo=UTC)
    decision = evaluate_referral_qualification(
        [
            BillingEvent(
                event_id="evt-1",
                kind=PAYMENT_SETTLED,
                occurred_at=moment,
                payment_id="pay-1",
            )
        ],
        evaluated_at=moment,
    )

    with pytest.raises(Exception, match="cannot assign to field"):
        decision.qualifies_now = True  # type: ignore[misc]

    assert maistro.referral.ReferralQualification.__dataclass_params__.frozen is True
    assert maistro.referral.BillingEvent.__dataclass_params__.frozen is True
