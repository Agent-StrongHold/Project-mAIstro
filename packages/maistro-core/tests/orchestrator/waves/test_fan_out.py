"""Mutation-grade unit tests for maistro.orchestrator.waves.fan_out."""

from __future__ import annotations

import pytest

from maistro.orchestrator.waves.fan_out import MAX_PARALLEL_CEILING, validate_fan_out_width
from maistro.orchestrator.waves.types import WaveSpec


def _spec(idx: int) -> WaveSpec:
    return WaveSpec(wave_id=f"w{idx}", agent_recipe="default", inputs={})


def test_validate_fan_out_width_ceiling_and_kwonly() -> None:
    assert MAX_PARALLEL_CEILING == 16
    specs_16 = tuple(_spec(i) for i in range(16))
    # Exact ceiling passes (kills MAX_PARALLEL_CEILING = 15)
    validate_fan_out_width(specs_16, max_parallel=16)

    # One above ceiling raises (kills MAX_PARALLEL_CEILING = 17)
    with pytest.raises(ValueError, match="MAX_PARALLEL_CEILING"):
        validate_fan_out_width((), max_parallel=17)

    # Exceeding max_parallel raises
    with pytest.raises(ValueError, match="exceeding max_parallel"):
        validate_fan_out_width(specs_16[:3], max_parallel=2)

    # Exact width == max_parallel passes
    validate_fan_out_width(specs_16[:2], max_parallel=2)

    # Keyword-only *, on max_parallel (kills *, -> /,)
    with pytest.raises(TypeError):
        validate_fan_out_width((), 1)  # type: ignore[misc]
