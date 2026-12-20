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


def tool_allowed_by_pack(profile: AdapterProfile, tool_name: str) -> bool:
    """Does the pack's own explicit allowlist (if it declares one) name ``tool_name``?"""
    return profile.tools_allow is None or tool_name in profile.tools_allow


def tool_permitted_for_profile(
    profile: AdapterProfile,
    tool_name: str,
    *,
    autonomy: Autonomy = "auto",
) -> bool:
    """A tool needs the pack's allowlist to name it AND its trust/autonomy to permit it.

    The allowlist only ever narrows: a verified pack that declares
    ``tools_allow`` loses every other tool, and an inferred pack still cannot
    run mutating tools under ``auto`` autonomy whatever it lists.
    """
    if not tool_allowed_by_pack(profile, tool_name):
        return False
    if profile.trust != PackTrust.INFERRED:
        return True
    if tool_name not in MUTATING_BUILDER_TOOLS:
        return True
    return autonomy != "auto"
