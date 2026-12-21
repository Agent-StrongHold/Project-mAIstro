"""Shared learning visibility predicates for memory and SQL stores."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from maistro.types.memory import LearningContext

#: The one optional axis whose empty value widens a read rather than matching
#: nothing. A learning with no ``agent_id`` is the org-wide shared pool every
#: agent-scoped read still sees — the convention both SQL twins shipped with
#: (``(agent_id = ? OR agent_id = '')``) and that the migration-legs suite
#: pins. ``org_id`` is not analogous: it is the security boundary and always
#: exact. ``team_id``/``user_id`` are exact identity axes: an empty value there
#: means "not recorded" (pre-#1156 rows), which must not silently widen a
#: read, because that would republish unknown-provenance rows to every
#: team or user in the org.
AGENT_EMPTY_WIDENS = "agent_id"


def matches_learning_scope(
    learning: object,
    *,
    org_id: str,
    team_id: str | None = None,
    user_id: str | None = None,
    agent_id: str | None = None,
) -> bool:
    """Apply the exact scope requested by a learning read.

    ``org_id`` is always bound, including the empty value, so an unscoped read
    cannot become a wildcard. The narrower axes are optional because callers
    that do not have that identity must retain the existing org-wide behavior.
    """
    if (getattr(learning, "org_id", "") or "") != org_id:
        return False
    for field, requested in (
        ("team_id", team_id),
        ("user_id", user_id),
        ("agent_id", agent_id),
    ):
        if not requested:
            continue
        value = getattr(learning, field, None)
        if field == AGENT_EMPTY_WIDENS:
            # `or ""` keeps memory equivalent to the SQL twins, which store
            # the dataclass's `None` as `''` ("no agent", the shared pool).
            if (value or "") not in (requested, ""):
                return False
        elif value != requested:
            return False
    return True


def learning_in_context(learning: object, *, context: LearningContext) -> bool:
    """Apply the applicability and ``avoid_in`` a learning declares (#2937).

    The one shared predicate for every backend's ``find_relevant`` and
    ``get_promoted``: the stores must not drift on when a declared row is
    injectable, exactly as ``matches_learning_scope`` keeps them from drifting
    on scope. A learning is an instruction interpolated into the agent's
    *system* prompt, so a row whose own metadata says "not here" must never
    reach that prompt through any backend.

    Rules:

    - ``avoid_in`` — a context the claim must not be applied in. An entry
      matching the current task type or one of the current tools (exact,
      case-insensitive) excludes the row entirely; exclusion is the point of
      the field, not a ranking hint.
    - ``applicability`` — axes where the correction applies, e.g.
      ``{"task_types": ["deploy"], "tools": ["bash"]}``. A row with declared
      applicability is injectable only when at least one declared
      (axis, value) pair matches the context; a row whose declared axes match
      nothing the caller supplies is not injected. ``task_types`` matches the
      task type, ``tools`` matches the tool names. A declared axis the
      predicate cannot evaluate (anything outside those two) matches nothing,
      because guessing a match for an unverifiable constraint is how a
      scoped row leaks out of scope.

    A context with no values at all is "unknown": neither rule has anything
    to match against, so the row's fate is left to the caller (the pre-M4B
    behaviour). This is what keeps context-free callers — the promoter's
    candidate enumeration, admin reads — from silently losing declared rows,
    while the prompt boundary, which always holds the agent's real context,
    gets the enforcement.
    """
    if not context.has_any_value():
        return True

    task_type = context.task_type.strip().casefold()
    tools = {tool.strip().casefold() for tool in context.tools if tool.strip()}

    avoid_in = [entry for entry in getattr(learning, "avoid_in", ()) if entry]
    for entry in avoid_in:
        normalized = entry.strip().casefold()
        if not normalized:
            continue
        if normalized == task_type or normalized in tools:
            return False

    applicability = getattr(learning, "applicability", None) or {}
    if not any(values for values in applicability.values()):
        return True

    for axis, values in applicability.items():
        if not values:
            continue
        axis_context = (task_type,) if axis == "task_types" else tools if axis == "tools" else ()
        if not axis_context:
            # A declared axis the caller supplied no values for: it cannot be
            # satisfied by this context, so it matches nothing.
            continue
        if any(value.strip().casefold() in axis_context for value in values if value):
            return True
    return False


def learning_scope_predicate(
    *,
    org_id: str,
    team_id: str | None = None,
    user_id: str | None = None,
    agent_id: str | None = None,
    placeholders: Iterator[str],
) -> tuple[str, list[str]]:
    """Return the same scope decision as :func:`matches_learning_scope` in SQL."""
    clauses = [f"org_id = {next(placeholders)}"]
    params = [org_id]
    for field, requested in (
        ("team_id", team_id),
        ("user_id", user_id),
        ("agent_id", agent_id),
    ):
        if not requested:
            continue
        placeholder = next(placeholders)
        if field == AGENT_EMPTY_WIDENS:
            clauses.append(f"({field} = {placeholder} OR {field} = '')")
        else:
            clauses.append(f"{field} = {placeholder}")
        params.append(requested)
    return " AND ".join(clauses), params


__all__ = [
    "AGENT_EMPTY_WIDENS",
    "learning_in_context",
    "learning_scope_predicate",
    "matches_learning_scope",
]
