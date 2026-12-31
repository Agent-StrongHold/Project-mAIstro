"""Memory access scope for retrieval queries (ADR-013; agent-owned W1 §4.2).

The rule lives here once and is compiled into two languages: `matches_scope`
decides in Python, `access_predicate` returns the same decision as SQL. A
durable store that re-typed the clauses would be a second spelling of a
visibility rule -- and the clauses here exist specifically to stop
cross-agent and cross-project leakage, so a drift between the spellings is a
leak (ADR-083026-a322).

W1 (#3231, spec §4.2/§4.3) replaces ADR-013's OR-composed scope hierarchy
with the ownership model: an episodic read is answered for one **resolved
access context** (:class:`MemoryAccess`) and composes **owner AND scope**,
never OR, never widened:

- **Owner first.** ``agent_id = :agent_id`` matches the record's
  authoritative owner. An ownerless row (``agent_id IS NULL``) matches no
  access context at all; a cross-agent row is unreachable no matter how
  relevant it is (AC-27, AC-28).
- **Scope second.** The row's scope ref type must be ``global`` (the owning
  agent's global memory), ``system``, or ``project`` -- and project only when
  the access context carries the *same* project id. When the access context
  has no project id, project-scoped rows are never returned (AC-53's sibling
  rule on the read side).
- **Fail closed.** Any missing component of the access context -- no agent,
  no principal, or the whole context absent -- means **no rows**, never a
  widened query (the discipline `persistence/outcome_scope.py` set: one rule,
  both twins, `None` fails closed). Callers that have not resolved a
  principal-to-agent context get ``[]``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from maistro.types.memory import EpisodicMemory, MemoryScope, MemoryScopeRef

if TYPE_CHECKING:
    from collections.abc import Iterator

#: Scope-ref types reachable through an access context: the owning agent's
#: global memory, the system namespace, and -- with a project id bound -- the
#: project scope. Session-scoped records are reached through the session axis,
#: which this access context deliberately does not carry.
_ACCESSIBLE: frozenset[MemoryScope] = frozenset(
    {MemoryScope.GLOBAL, MemoryScope.SYSTEM, MemoryScope.PROJECT}
)

#: A SQL boolean that matches no rows, in the dialect both twins speak. The
#: one spelling of "fail closed" for a query that must not run widened.
_NO_ROWS = "FALSE"


@dataclass(frozen=True)
class MemoryAccess:
    """The resolved, authorized access context for episodic reads (§4.2 1-2).

    Produced **before** retrieval: the acting principal (user or agent) has
    already resolved to the owning :class:`~maistro.agents.persistent.PersistentAgent`
    and its authorized scope. ``agent_id`` is the owner whose memory may be
    read; ``principal_id`` is who is acting (authorization principal and
    provenance contributor -- never the ownership key); ``project_id`` is the
    project context, ``None`` when the read is not in a project.

    A blank ``agent_id`` or ``principal_id`` means the context never resolved;
    :attr:`resolved` is then ``False`` and every scope predicate answers *no
    rows* rather than guessing. ``""`` as a project id is normalized to
    ``None`` -- an empty project id cannot address project scope (scope refs
    require a non-empty id), so both spellings read identically: project rows
    are unreachable.
    """

    agent_id: str
    principal_id: str
    project_id: str | None = None

    def __post_init__(self) -> None:
        if self.project_id == "":
            object.__setattr__(self, "project_id", None)

    @property
    def resolved(self) -> bool:
        """Whether every component the rule composes is present and non-blank.

        The predicate never raises on a half-resolved context; it refuses to
        answer. ``resolved`` is the shared "missing component" check both
        spellings use, so Python and SQL cannot disagree about when to fail.
        """
        return bool((self.agent_id or "").strip()) and bool((self.principal_id or "").strip())


def matches_scope(memory: EpisodicMemory, access: MemoryAccess | None) -> bool:
    """Whether one memory is inside the authorized access context.

    Owner AND scope, evaluated as `access_predicate` renders it:

    * the record's ``agent_id`` equals the access context's owner;
    * its scope ref type is ``global``/``system`` (the owner's global memory
      and the system namespace), or ``project`` with the same project id.

    Any missing component of the access context means ``False`` -- no rows,
    never a widened query. A record whose ``scope`` is not a
    :class:`MemoryScopeRef` (only constructible by bypassing the record's
    ``__post_init__``) also matches nothing: fail closed, do not guess.
    """
    if access is None or not access.resolved:
        return False
    if (memory.agent_id or "") != access.agent_id:
        return False
    scope = memory.scope
    if not isinstance(scope, MemoryScopeRef):
        return False
    if scope.type == MemoryScope.PROJECT:
        return access.project_id is not None and scope.project_id == access.project_id
    return scope.type in (MemoryScope.GLOBAL, MemoryScope.SYSTEM)


def access_predicate(
    access: MemoryAccess | None,
    placeholders: Iterator[str],
) -> tuple[str, list[str]]:
    """`matches_scope` as a SQL boolean expression, plus its bound parameters.

    `placeholders` yields the parameter markers of the caller's driver -- `$2`,
    `$3`, ... for asyncpg, an endless `?` for SQLite -- so the one rule serves
    both without a dialect flag. Every value reaches the statement as a bound
    parameter; the only text this builds is column names and the literal scope
    names, all from this module.

    Given a resolved context with a project id, the predicate is the spec's
    §4.2 shape: ``agent_id = :agent AND scope.type IN ('global', 'system',
    'project') AND (scope.type != 'project' OR project_id = :project)``.
    Without a project id the project arm is dropped entirely, so
    project-scoped rows are never returned. An unresolved or absent context
    compiles to ``FALSE`` -- the query matches nothing rather than widening,
    so a store that forgets to short-circuit still cannot leak.

    Legacy scope values (``agent``/``user``/``team``/``organization``/
    ``session`` -- pre-re-key rows) are outside ``IN ('global', 'system',
    'project')`` and therefore invisible until migration 084 re-keys them:
    the migration window fails closed on the durable side, matching the
    Python rule's refusal of non-ref scopes.
    """
    if access is None or not access.resolved:
        return _NO_ROWS, []
    params: list[str] = [access.agent_id]
    agent = next(placeholders)
    if access.project_id is None:
        return f"(agent_id = {agent} AND scope IN ('global', 'system'))", params
    params.append(access.project_id)
    project = next(placeholders)
    return (
        f"(agent_id = {agent} AND scope IN ('global', 'system', 'project')"
        f" AND (scope != 'project' OR project_id = {project}))",
        params,
    )


__all__ = ["MemoryAccess", "access_predicate", "matches_scope"]
