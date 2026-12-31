"""SPEC-182 Phase 1 — import-surface smoke test."""

from __future__ import annotations


def test_adr_058_public_exports_importable() -> None:
    from maistro.a2a import (
        A2ABroker,
        A2ADelegator,
        A2AError,
        A2ATask,
        DelegationBudget,
        DelegationMode,
        DelegationRefused,
        DelegationResult,
        GuestPeerManager,
        LocalTransport,
        PeerTrust,
        Transport,
    )

    assert issubclass(DelegationRefused, A2AError)
    for exported in (
        A2ABroker,
        A2ADelegator,
        A2ATask,
        DelegationBudget,
        DelegationMode,
        DelegationResult,
        GuestPeerManager,
        LocalTransport,
        PeerTrust,
        Transport,
    ):
        assert exported is not None


def test_all_names_resolve() -> None:
    import maistro.a2a as a2a

    for name in a2a.__all__:
        assert getattr(a2a, name) is not None


def test_delegator_keeps_capability_registry_without_a_queue() -> None:
    from maistro.a2a import A2ADelegator, DelegationMode

    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["coder"])
    assert (
        delegator.resolve_target(
            "planner",
            "x",
            "coder",
            delegation_mode=DelegationMode.ALLOW_LIST,
        )
        == "coder"
    )
    assert not hasattr(delegator, "_tasks")
