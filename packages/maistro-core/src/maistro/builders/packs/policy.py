"""Model-pack trust caps for Builders tools (SPEC-121526-2cb5)."""

from __future__ import annotations

from typing import Literal

from maistro.builders.packs.compile import AdapterProfile
from maistro.builders.packs.schema import PackTrust

Autonomy = Literal["auto", "supervised", "stage_gated"]

MUTATING_BUILDER_TOOLS = frozenset(
    {
        "write_file",
        "edit_file",
        "run_command",
        "run_tests",
        "run_lint",
    }
)


def tool_permitted_for_profile(
    profile: AdapterProfile,
    tool_name: str,
    *,
    autonomy: Autonomy = "auto",
) -> bool:
    """Inferred packs cannot run mutating tools under ``auto`` autonomy."""
    if profile.trust != PackTrust.INFERRED:
        return True
    if tool_name not in MUTATING_BUILDER_TOOLS:
        return True
    return autonomy != "auto"
