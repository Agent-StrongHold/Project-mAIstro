"""The #3133 chat tool census and contribution door.

The chat tool surface must stay in three tables that cannot drift apart:
`_TOOL_HANDLERS` (what can run), the gate's `TOOL_EFFECTS` (what its
authorization is), and `PM_TOOLS` (what the model can see). The census
artifact is the checked-in statement of that surface; these tests compare it
against what would actually dispatch, prove the retired aliases have no row
left anywhere, and exercise the registration door a third-party package uses
so contributing a tool needs zero host code edits.
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_REPO_ROOT = _BACKEND.parents[2]
CENSUS_PATH = _REPO_ROOT / "docs/architecture/provider-independence/chat-tool-census.json"

from services import chat_completion, chat_gate, tool_executor  # noqa: E402
from services.chat_completion import (  # noqa: E402
    _TOOL_HANDLERS,
    TOOL_ALIASES,
    TOOL_DISPOSITIONS,
    chat_tool_census,
    register_chat_tool,
    unregister_chat_tool,
)
from services.chat_gate import (  # noqa: E402
    TOOL_EFFECT_NETWORK,
    TOOL_EFFECTS,
    gate_tool_dispatch,
)

RETIRED_ALIASES = ("get_jira_issue",)


def _artifact() -> dict[str, Any]:
    with CENSUS_PATH.open() as fh:
        return json.load(fh)


def _reset(name: str, aliases: tuple[str, ...]) -> None:
    """Best-effort cleanup so a failing test cannot poison later ones."""
    chat_completion._CONTRIBUTED_TOOLS.pop(name, None)
    _TOOL_HANDLERS.pop(name, None)
    TOOL_EFFECTS.pop(name, None)
    TOOL_DISPOSITIONS.pop(name, None)
    for alias in aliases:
        _TOOL_HANDLERS.pop(alias, None)
        TOOL_EFFECTS.pop(alias, None)
        TOOL_ALIASES.pop(alias, None)


# ── AC-1: the machine-readable census matches the live surface ──────────────


def test_census_matches_the_live_surface() -> None:
    live = chat_tool_census()
    artifact = _artifact()
    assert artifact["counts"] == live["counts"]
    assert artifact["tools"] == live["tools"]
    assert artifact["retired_aliases"] == live["retired_aliases"]
    dag_names = sorted(tool_executor.TOOLS)
    assert [row["name"] for row in artifact["dag_tools"]] == dag_names


def test_every_handler_is_classified_and_every_policy_entry_is_callable() -> None:
    handlers = set(_TOOL_HANDLERS)
    policy = set(TOOL_EFFECTS)
    assert handlers == policy, (
        "the dispatch registry and the policy table must cover exactly the "
        f"same names; handlers-only={sorted(handlers - policy)}, "
        f"policy-only={sorted(policy - handlers)}"
    )


def test_every_alias_points_at_a_registered_canonical() -> None:
    for alias, canonical in TOOL_ALIASES.items():
        assert canonical in _TOOL_HANDLERS, f"alias {alias} dangles: {canonical} missing"
        assert alias in _TOOL_HANDLERS
        assert _TOOL_HANDLERS[alias] is _TOOL_HANDLERS[canonical]
        assert TOOL_EFFECTS[alias] == TOOL_EFFECTS[canonical]


def test_the_census_records_a_disposition_for_every_tool() -> None:
    census = chat_tool_census()
    forms = set(chat_completion.DISPOSITION_FORMS)
    for tool in census["tools"]:
        assert tool["disposition"] in forms, tool["name"]
        assert tool["family"], tool["name"]
        assert tool["credential_owner"], tool["name"]


# ── AC-2: no retired alias has consumers ────────────────────────────────────


@pytest.mark.parametrize("name", RETIRED_ALIASES)
def test_retired_aliases_have_no_row_left_anywhere(name: str) -> None:
    assert name not in _TOOL_HANDLERS
    assert name not in TOOL_EFFECTS
    assert name not in TOOL_ALIASES
    schemas = [t.get("function", {}).get("name") for t in chat_completion.PM_TOOLS]
    assert name not in schemas
    for members in chat_completion.TOOL_SCOPES.values():
        if members:
            assert name not in members


def test_the_census_records_the_retirement_evidence() -> None:
    retired = {row["name"]: row for row in chat_tool_census()["retired_aliases"]}
    assert set(retired) == set(RETIRED_ALIASES)
    for row in retired.values():
        assert row["canonical"] in _TOOL_HANDLERS
        assert "consumers" in row and row["consumers"].strip()


def test_retained_aliases_dispatch_under_the_same_policy_as_their_canonical() -> None:
    for alias, canonical in TOOL_ALIASES.items():
        assert gate_tool_dispatch(alias, "user-1") is None
        assert gate_tool_dispatch(canonical, "user-1") is None
        refused_alias = gate_tool_dispatch(alias, "")
        refused_canonical = gate_tool_dispatch(canonical, "")
        assert refused_alias is not None and refused_canonical is not None
        assert refused_alias.reason == refused_canonical.reason


# ── AC-3: removing an optional package cannot break unrelated services ──────


@pytest.mark.asyncio
async def test_a_contributed_tool_registers_dispatches_and_unregisters_cleanly() -> None:
    """A package contributes through the door, and its removal takes exactly
    the rows the contribution added — every unrelated tool keeps its handler,
    policy class, schema, and scope membership."""
    calls: list[dict[str, Any]] = []

    async def contributed(args: dict[str, Any], user_id: str, _pat: str | None) -> dict[str, Any]:
        calls.append({"args": args, "user_id": user_id})
        return {"contributed": True}

    schema = {
        "type": "function",
        "function": {
            "name": "vendor_gadget",
            "description": "A contributed gadget",
            "parameters": {"type": "object", "properties": {}},
        },
    }
    before_handlers = set(_TOOL_HANDLERS)
    before_effects = dict(TOOL_EFFECTS)
    before_schemas = list(chat_completion.PM_TOOLS)
    _reset("vendor_gadget", ("vendor_gadget_pro"))
    try:
        register_chat_tool(
            "vendor_gadget",
            contributed,
            effect=TOOL_EFFECT_NETWORK,
            schema=schema,
            aliases=("vendor_gadget_pro",),
            family="vendor",
            disposition="declarative package",
        )

        assert _TOOL_HANDLERS["vendor_gadget"] is contributed
        assert _TOOL_HANDLERS["vendor_gadget_pro"] is contributed
        assert TOOL_EFFECTS["vendor_gadget"] == TOOL_EFFECT_NETWORK
        assert TOOL_EFFECTS["vendor_gadget_pro"] == TOOL_EFFECT_NETWORK
        assert schema in chat_completion.PM_TOOLS
        # Zero host edits: the tool dispatches through the existing path, and
        # the gate authorizes it from the contribution's declared class.
        result = await chat_completion._execute_tool("vendor_gadget_pro", {}, "user-1")
        assert result == {"contributed": True}
        assert calls == [{"args": {}, "user_id": "user-1"}]
    finally:
        unregister_chat_tool("vendor_gadget")

    assert set(_TOOL_HANDLERS) == before_handlers
    assert before_effects == TOOL_EFFECTS
    assert before_schemas == chat_completion.PM_TOOLS
    assert "vendor_gadget" not in TOOL_DISPOSITIONS
    assert "vendor_gadget" not in TOOL_ALIASES
    with pytest.raises(ValueError, match="not registered through register_chat_tool"):
        unregister_chat_tool("vendor_gadget")


@pytest.mark.asyncio
async def test_unregistering_a_contribution_leaves_unrelated_tools_dispatchable() -> None:
    async def contributed(args: dict[str, Any], user_id: str, _pat: str | None) -> dict[str, Any]:
        return {}

    register_chat_tool("vendor_gone", contributed, effect=TOOL_EFFECT_NETWORK)
    try:
        unregister_chat_tool("vendor_gone")
    except Exception:
        _reset("vendor_gone", ())
        raise
    # The canonical shipped tools are untouched by the removal.
    for name in ("memory_search", "list_workflows"):
        decision = gate_tool_dispatch(name, "user-1")
        assert decision is None
        assert name in _TOOL_HANDLERS
    assert await chat_completion._execute_tool("memory_search", {}, "user-1") is not None


# ── AC-4: a new third-party tool requires zero host code changes ────────────


def test_contributions_cannot_weaken_or_shadow_the_shipped_surface() -> None:
    async def contributed(args: dict[str, Any], user_id: str, _pat: str | None) -> dict[str, Any]:
        return {}

    try:
        with pytest.raises(ValueError, match="already registered"):
            register_chat_tool("memory_search", contributed, effect=TOOL_EFFECT_NETWORK)
        with pytest.raises(ValueError, match="unknown tool effect class"):
            register_chat_tool("vendor_weak", contributed, effect="unrestricted")
        with pytest.raises(ValueError, match="invalid tool name"):
            register_chat_tool("Not-A-Name", contributed, effect=TOOL_EFFECT_NETWORK)
        with pytest.raises(ValueError, match="already registered"):
            register_chat_tool(
                "vendor_shadow",
                contributed,
                effect=TOOL_EFFECT_NETWORK,
                aliases=("poll_jira",),
            )
        with pytest.raises(ValueError, match="invalid disposition"):
            register_chat_tool(
                "vendor_retired", contributed, effect=TOOL_EFFECT_NETWORK, disposition="retired"
            )
        with pytest.raises(ValueError, match="OpenAI function schema"):
            register_chat_tool(
                "vendor_bad_schema",
                contributed,
                effect=TOOL_EFFECT_NETWORK,
                schema={"type": "function", "function": {"name": "other_name"}},
            )
    finally:
        for name in (
            "vendor_weak",
            "vendor_shadow",
            "vendor_retired",
            "vendor_bad_schema",
        ):
            _reset(name, ())
    # A refused contribution leaves no partial state behind.
    for name in ("vendor_weak", "vendor_shadow", "vendor_retired", "vendor_bad_schema"):
        assert name not in _TOOL_HANDLERS and name not in TOOL_EFFECTS


@pytest.mark.asyncio
async def test_dag_dispatch_is_registry_driven_too() -> None:
    """The browser/search family dispatches by spec, not by branch: a new
    tool joins `TOOLS` and `dispatch_tool` reaches it with no dispatcher
    edit, and the shipped contract strings survive."""
    from services.tool_executor import DagToolSpec, dispatch_tool

    seen: list[str] = []

    async def gadget(value: str) -> dict[str, Any]:
        seen.append(value)
        return {"value": value}

    spec = DagToolSpec(
        "vendor_dag_gadget", lambda: gadget, lambda args: (str(args.get("value", "")),)
    )
    try:
        tool_executor.register_dag_tool(spec)
        assert await dispatch_tool("vendor_dag_gadget", {"value": "x"}) == {"value": "x"}
        assert seen == ["x"]
        # Membership alone is what the legacy node checks before dispatch.
        assert "vendor_dag_gadget" in tool_executor.TOOLS
    finally:
        tool_executor.unregister_dag_tool("vendor_dag_gadget")

    assert await dispatch_tool("make_coffee", {}) == "Tool 'make_coffee' not available"
    bad = await dispatch_tool("web_search", {"max_results": "not-a-number"})
    assert isinstance(bad, str) and bad.startswith("Error: bad arguments for tool 'web_search'")


def test_dag_registration_refuses_collisions_and_junk() -> None:
    from services.tool_executor import DagToolSpec

    spec = DagToolSpec("web_search", lambda: tool_executor.web_search, lambda args: ())
    with pytest.raises(ValueError, match="already registered"):
        tool_executor.register_dag_tool(spec)
    with pytest.raises(ValueError, match="invalid DAG tool name"):
        tool_executor.register_dag_tool(
            DagToolSpec("Bad Name", lambda: tool_executor.web_search, lambda args: ())
        )
    assert set(tool_executor.TOOLS) == {"web_search", "browse_url", "clarify"}


# ── Scope hygiene: every scope member is a callable tool ────────────────────


def test_scope_lists_only_callable_tools() -> None:
    for scope, members in chat_completion.TOOL_SCOPES.items():
        if members is None:
            continue
        for name in members:
            assert name in _TOOL_HANDLERS, f"scope {scope} names uncallable tool {name}"
            assert name in TOOL_EFFECTS


def test_policy_version_names_the_census_shape() -> None:
    # The gate bumps its version whenever classification changes shape; the
    # #3133 census did (persona classification + retirement + the door), so
    # recorded decisions must name rules at least this new.
    major = int(chat_gate.POLICY_VERSION.split("/")[-1])
    assert major >= 4
