"""Capability registry for in-installation handoff (#3337)."""

from __future__ import annotations

import pytest

from maistro.a2a.delegate import A2ADelegator, DelegationMode


def test_register_agent_capability_records_targets() -> None:
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["coder", "reviewer"])
    assert delegator.resolve_target(
        "planner", "do x", "coder", DelegationMode.ALLOW_LIST
    ) == "coder"


def test_resolve_target_none_mode_with_to_agent_raises() -> None:
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["coder"])
    with pytest.raises(ValueError, match="Cannot specify to_agent with delegation_mode=NONE"):
        delegator.resolve_target("planner", "x", "coder", DelegationMode.NONE)


def test_resolve_target_no_capabilities_raises() -> None:
    delegator = A2ADelegator()
    with pytest.raises(ValueError, match="Agent planner has no delegation capabilities"):
        delegator.resolve_target("planner", "x", None, DelegationMode.ALLOW_ALL)


def test_resolve_target_to_agent_not_in_capabilities_raises() -> None:
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["coder"])
    with pytest.raises(ValueError, match=r"Agent planner cannot delegate to reviewer"):
        delegator.resolve_target(
            "planner", "x", "reviewer", DelegationMode.ALLOW_LIST
        )


def test_resolve_target_auto_select_allow_all_picks_first_capability() -> None:
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["coder", "reviewer"])
    assert (
        delegator.resolve_target("planner", "x", None, DelegationMode.ALLOW_ALL) == "coder"
    )


def test_resolve_target_auto_select_allow_list_uses_priority_tier() -> None:
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["coder", "reviewer"])
    delegator.register_agent_capability("coder", ["P1"])
    delegator.register_agent_capability("reviewer", ["P0"])
    assert (
        delegator.resolve_target("planner", "x", None, DelegationMode.ALLOW_LIST)
        == "reviewer"
    )


def test_select_from_priority_falls_back_to_first_agent_when_no_tier_matches() -> None:
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["coder", "reviewer"])
    assert (
        delegator.resolve_target("planner", "x", None, DelegationMode.ALLOW_LIST) == "coder"
    )


def test_resolve_target_unknown_mode_defaults_to_first_capability() -> None:
    delegator = A2ADelegator()
    delegator.register_agent_capability("planner", ["coder", "reviewer"])
    assert delegator.resolve_target("planner", "x", None, DelegationMode.NONE) == "coder"


def test_delegator_has_no_in_memory_task_queue() -> None:
    delegator = A2ADelegator()
    assert not hasattr(delegator, "_tasks")
    assert not hasattr(delegator, "delegate_task")
    delegator.set_completion_handler(lambda _task: None)
