"""Coverage for maistro.security.task_policy.InMemoryTaskAcceptancePolicy (was 0%)."""

from __future__ import annotations

import math

from maistro.security.task_policy import InMemoryTaskAcceptancePolicy, TaskAcceptancePolicy


def test_task_creation_allowed_by_default() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    assert policy.check_task_creation("u1", "agent-a") is True


def test_deny_agent_blocks_only_that_user_agent_pair() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    policy.deny_agent("u1", "agent-a")

    assert policy.check_task_creation("u1", "agent-a") is False
    assert policy.check_task_creation("u1", "agent-b") is True
    assert policy.check_task_creation("u2", "agent-a") is True


def test_check_budget_rejects_unknown_tier() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    assert policy.check_budget("u1", "P99") is False


def test_check_budget_passes_with_no_budgets_specified() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    assert policy.check_budget("u1", "P2") is True


def test_check_budget_cost_within_limit_passes() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    assert policy.check_budget("u1", "P0", cost_budget=10.0) is True


def test_check_budget_cost_over_limit_fails() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    assert policy.check_budget("u1", "P0", cost_budget=10.01) is False


def test_check_budget_wall_clock_within_limit_passes() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    assert policy.check_budget("u1", "P1", wall_clock_seconds=600) is True


def test_check_budget_wall_clock_over_limit_fails() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    assert policy.check_budget("u1", "P1", wall_clock_seconds=600.01) is False


def test_check_budget_token_within_calculated_limit_passes() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    # P0: base 200_000 / log2(0 + 2) == 200_000 / 1 == 200_000
    expected_max = 200_000 / math.log2(0 + 2)
    assert policy.check_budget("u1", "P0", token_budget=expected_max) is True


def test_check_budget_token_over_calculated_limit_fails() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    expected_max = 200_000 / math.log2(0 + 2)
    assert policy.check_budget("u1", "P0", token_budget=expected_max + 1) is False


def test_higher_priority_tier_has_smaller_log_divisor_more_tokens_relatively() -> None:
    # P5 priority=5 -> divisor log2(7); P0 priority=0 -> divisor log2(2)=1.
    policy = InMemoryTaskAcceptancePolicy()
    p0_max = 200_000 / math.log2(0 + 2)
    p5_max = 25_000 / math.log2(5 + 2)
    assert policy.check_budget("u1", "P0", token_budget=p0_max) is True
    assert policy.check_budget("u1", "P5", token_budget=p5_max) is True
    assert policy.check_budget("u1", "P5", token_budget=p5_max + 1) is False


def test_set_budget_limit_overrides_max_cost() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    policy.set_budget_limit("P0", max_cost=1.0)
    assert policy.check_budget("u1", "P0", cost_budget=1.0) is True
    assert policy.check_budget("u1", "P0", cost_budget=1.01) is False


def test_set_budget_limit_overrides_max_seconds() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    policy.set_budget_limit("P0", max_seconds=10)
    assert policy.check_budget("u1", "P0", wall_clock_seconds=10) is True
    assert policy.check_budget("u1", "P0", wall_clock_seconds=11) is False


def test_set_budget_limit_overrides_max_tokens() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    policy.set_budget_limit("P0", max_tokens=1_000)
    expected_max = 1_000 / math.log2(0 + 2)
    assert policy.check_budget("u1", "P0", token_budget=expected_max) is True
    assert policy.check_budget("u1", "P0", token_budget=expected_max + 1) is False


def test_set_budget_limit_partial_update_leaves_other_fields_untouched() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    policy.set_budget_limit("P0", max_cost=2.0)
    # max_seconds for P0 should remain the original 300.
    assert policy.check_budget("u1", "P0", wall_clock_seconds=300) is True
    assert policy.check_budget("u1", "P0", wall_clock_seconds=301) is False


def test_check_budget_multiple_dimensions_fail_independently() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    # cost ok, time over limit -> overall False
    assert (
        policy.check_budget(
            "u1",
            "P3",
            cost_budget=5.0,
            wall_clock_seconds=99999,
        )
        is False
    )


def test_task_acceptance_policy_protocol_and_all_tier_boundaries() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    assert isinstance(policy, TaskAcceptancePolicy)

    expected_tiers = [
        ("P0", 10.0, 300, 200_000, 0),
        ("P1", 5.0, 600, 150_000, 1),
        ("P2", 20.0, 3600, 100_000, 2),
        ("P3", 10.0, 1800, 75_000, 3),
        ("P4", 50.0, 7200, 50_000, 4),
        ("P5", 100.0, 14400, 25_000, 5),
    ]
    for tier, max_cost, max_seconds, base_tokens, priority in expected_tiers:
        max_tokens = base_tokens / math.log2(priority + 2)
        # Strictly below limit passes (kills > -> != on all three checks)
        assert (
            policy.check_budget(
                "u1",
                tier,
                token_budget=max_tokens - 0.5,
                cost_budget=max_cost - 0.5,
                wall_clock_seconds=max_seconds - 0.5,
            )
            is True
        )
        # At exact limit passes (kills N -> N - 1)
        assert (
            policy.check_budget(
                "u1",
                tier,
                token_budget=max_tokens,
                cost_budget=max_cost,
                wall_clock_seconds=max_seconds,
            )
            is True
        )
        # Slightly above each limit fails (kills N -> N + 1 and bitwise priority+2 mutants)
        assert policy.check_budget("u1", tier, token_budget=max_tokens + 0.1) is False
        assert policy.check_budget("u1", tier, cost_budget=max_cost + 0.1) is False
        assert policy.check_budget("u1", tier, wall_clock_seconds=max_seconds + 0.1) is False

    # Fallback base_tokens=100_000 for an unconfigured tier
    assert math.isclose(
        policy._calculate_token_budget("P6"), 100_000 / math.log2(8), rel_tol=0.0, abs_tol=1e-9
    )
