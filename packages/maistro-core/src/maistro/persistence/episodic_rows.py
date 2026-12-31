"""The one mapping between `EpisodicMemory` and a row of `episodic_memories`.

Shared by `PgEpisodicStore` and `SqliteEpisodicStore` rather than written twice.
Two backends spelling the same twenty-column mapping is how a field comes to be
written by one and dropped by the other -- and the fields this table gained in
migration 026 (`project_id`, `decay_rate`, `shared`, `flagged_for_review`) are
exactly the ones that had been on the record with no column at all
(ADR-083026-a322).

The readers are deliberately tolerant of both drivers' representations: asyncpg
hands back `datetime`, `bool` and (with the JSON codecs registered) `dict`,
while SQLite hands back ISO strings, integers and JSON text. One `from_row`
that accepts both is one place to be right.

**W1 re-key (#3231, spec §4.3/§4.4).** The row now carries the ownership
model the record carries: `agent_id` is the authoritative owner (NULL for a
pre-re-key row nobody claimed -- invisible to scoped reads, never guessed),
`scope` holds the scope-ref *type* (`global`/`project`/`system`),
`project_id` the ref's project id (empty string = not project-bound), and
`provenance` the contributors/evidence JSON. `user_id` stays a written column
for legacy SQL readers, derived from the first contributor -- never a key.
The embedding stays inline in the row (§4.4: inherit the row's keys), so a
derived artifact carries the row's owner and scope by construction (AC-34).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from maistro.types.memory import (
    EpisodicMemory,
    MemoryProvenance,
    MemoryScope,
    MemoryScopeRef,
    MemoryTier,
)

#: How many scope-matching rows `retrieve` ranks over, taken in weight order.
#:
#: A real difference from `InMemoryEpisodicStore`, which ranks over everything,
#: and the bound is by weight on purpose: the tier ladder's premise is that
#: weight is how much a memory matters, so the heaviest rows are the right
#: candidates to keep. Below this many matching memories the durable stores and
#: the in-memory one return identical answers, and the conformance suite
#: asserts that. Here rather than in either store, so the two agree by
#: construction (ADR-083026-a322).
RETRIEVAL_CANDIDATE_CAP = 500

#: Every column a store writes, in the order `to_row` returns them. `id` is
#: excluded: it is the table's surrogate key and no part of the record.
COLUMNS: tuple[str, ...] = (
    "memory_id",
    "tier",
    "content",
    "weight",
    "org_id",
    "team_id",
    "agent_id",
    "user_id",
    "scope",
    "project_id",
    "source",
    "context",
    "reinforcement_count",
    "contradiction_count",
    "created_at",
    "last_accessed_at",
    "deleted",
    "decay_rate",
    "shared",
    "flagged_for_review",
    "run_id",
    "node_run_id",
    "attempt_id",
    "provenance",
)


def to_row(memory: EpisodicMemory, *, text_timestamps: bool) -> tuple[Any, ...]:
    """The record as bound parameters, in `COLUMNS` order.

    **`context` is always JSON text**, on both drivers. Handing asyncpg a `dict`
    works only when the connection carries the codecs
    `maistro.persistence.get_pool` registers, and `create_container` accepts a
    caller-supplied pool that need not — on which every episodic write raised
    `DataError: expected str, got dict` (Codex, #710). The PostgreSQL statement
    casts the parameter `::text::jsonb`, which stores a real JSON object on
    either kind of pool; passing the text *without* that cast is worse than the
    dict, because a registered codec then `json.dumps` the string again and the
    column holds a JSON string that `->>` cannot read into.

    `text_timestamps` is the one thing that still differs: PostgreSQL has a
    timestamp type and asyncpg binds `datetime` to it, while SQLite takes text —
    and passing a `datetime` to sqlite3 works only through an adapter deprecated
    in 3.12.

    The producer ids arrive already resolved by the store that called this
    (`observed_provenance`, #64); `or None` rather than `""` for the same
    reason `ExecutionProvenance.as_columns` gives — an empty string in a
    nullable column reads as a Run whose id is empty, which is a claim no
    memory outside an execution should be making.

    W1 re-key (#3231): `agent_id` and `user_id` follow the same `or None`
    discipline — an ownerless record stores NULL in the owner column, the one
    spelling the scope predicates and the migration backfill both treat as
    "invisible until claimed"; the derived legacy attribution column stores
    the first contributor or NULL. `scope` holds the scope-ref *type* and
    `project_id` the ref's project id; `provenance` is JSON text exactly the
    way `context` is, and for the same driver-portability reason.
    """
    context = json.dumps(dict(memory.context), sort_keys=True)
    created: Any = memory.created_at
    accessed: Any = memory.last_accessed_at
    if text_timestamps:
        created = memory.created_at.isoformat()
        accessed = memory.last_accessed_at.isoformat()
    scope = memory.scope
    scope_type = str(scope.type) if isinstance(scope, MemoryScopeRef) else str(scope)
    return (
        memory.memory_id,
        str(memory.tier),
        memory.content,
        memory.weight,
        memory.org_id,
        memory.team_id,
        memory.agent_id or None,
        memory.user_id or None,
        scope_type,
        memory.project_id,
        memory.source,
        context,
        memory.reinforcement_count,
        memory.contradiction_count,
        created,
        accessed,
        memory.deleted,
        memory.decay_rate,
        memory.shared,
        memory.flagged_for_review,
        memory.run_id or None,
        memory.node_run_id or None,
        memory.attempt_id or None,
        _provenance_json(memory.provenance),
    )


def _provenance_json(provenance: MemoryProvenance) -> str:
    """Provenance as JSON text, the `context` discipline, `sort_keys` and all.

    A fresh list is built from the record's lists rather than dumping the
    record itself: `to_row` callers hand the store a record they keep a
    reference to, and a mapping later mutation into a stored string would be
    a durability claim the caller never made.
    """
    return json.dumps(
        {
            "contributors": list(provenance.contributors),
            "evidence_refs": list(provenance.evidence_refs),
        },
        sort_keys=True,
    )


def _moment(value: Any) -> datetime:
    """A stored timestamp as an aware UTC `datetime`.

    Aware, always: `tick_decay` subtracts `last_accessed_at` from `now`, and a
    naive value there raises rather than decaying wrongly -- which is the better
    failure, but not one a store should be able to hand out.
    """
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        moment = datetime.fromisoformat(value)
    else:
        return datetime.now(UTC)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _context(value: Any) -> dict[str, Any]:
    """A stored context as the mapping that was written, values intact.

    Not `{k: str(v)}`: `EpisodicMemory.context` is `dict[str, Any]` and the
    in-memory store keeps what it was handed, so coercing here would make a
    number come back as `"2"` from a durable store and `2` from the volatile
    one — a difference the conformance suite exists to rule out (Codex, #710).

    Both driver shapes are accepted because both occur: asyncpg hands back a
    `dict` when the JSON codecs are registered and the raw text when they are
    not.
    """
    if isinstance(value, dict):
        return {str(key): item for key, item in value.items()}
    if isinstance(value, str) and value:
        # Fail-loud is the design: this column is written by to_row's
        # json.dumps, and an unparseable value is corruption a store must
        # surface, not context a compatibility shim should silently drop.
        loaded = json.loads(
            value
        )  # pi-lens-ignore: unchecked-throwing-call-python -- written by to_row's json.dumps; corruption must fail loud
        return {str(key): item for key, item in loaded.items()} if isinstance(loaded, dict) else {}
    return {}


def _provenance(value: Any) -> MemoryProvenance | None:
    """A stored provenance column as the record holds it, `None` when absent.

    Both driver shapes are accepted, as `_context` does. The migration's
    `"unowned"` marker reads as what it is — an empty contributor/evidence
    record — because invisibility of unowned rows comes from the NULL owner
    column, never from a marker a later write could strip. Corrupt text
    raises, matching `_context`'s fail-loud discipline.
    """
    if isinstance(value, dict):
        loaded = value
    elif isinstance(value, str) and value:
        # Corrupt text raises, matching `_context`'s fail-loud discipline:
        # the column is written by `_provenance_json`'s json.dumps.
        parsed = json.loads(
            value
        )  # pi-lens-ignore: unchecked-throwing-call-python -- written by _provenance_json; corruption must fail loud
        if not isinstance(parsed, dict):
            return MemoryProvenance()
        loaded = parsed
    else:
        return None
    return MemoryProvenance(
        contributors=[str(item) for item in loaded.get("contributors") or []],
        evidence_refs=[str(item) for item in loaded.get("evidence_refs") or []],
    )


def _row_provenance(row: Any) -> MemoryProvenance:
    """The provenance a row contributes to its record.

    The JSONB column when present; otherwise — a pre-re-key row — the legacy
    `user_id` column becomes the first contributor, the same derivation the
    record's own compatibility layer makes. A row with neither reads as empty
    provenance: contributor-less, and if it is also ownerless, invisible.
    """
    getter = getattr(row, "get", None)
    if getter is not None:
        provenance = _provenance(getter("provenance"))
        if provenance is not None:
            return provenance
        legacy_user = getter("user_id")
        if legacy_user:
            return MemoryProvenance(contributors=[str(legacy_user)])
    return MemoryProvenance()


def _text(row: Any, column: str) -> str:
    """A text column as the record holds it: `""`, never `None`."""
    return str(row[column] or "")


def _owner(row: Any) -> str:
    """The owner column. NULL stays the empty owner of an unclaimed row."""
    value = row["agent_id"]
    if value is None:
        return ""
    return str(value)


def _scope(row: Any) -> MemoryScope:
    """The stored scope, or global when the column is blank."""
    raw = row["scope"]
    if not raw:
        return MemoryScope.GLOBAL
    return MemoryScope(raw)


def from_row(row: Any) -> EpisodicMemory:
    """A row -- anything indexable by column name -- as an `EpisodicMemory`.

    The row's legacy spelling is accepted and normalized by the record's own
    `__post_init__` (the same migration-084 rule that re-keyed the row):
    `scope` arrives as the enum value from the column, `project_id` as the
    plain column, and a row with no `provenance` JSON but a `user_id` derives
    its first contributor from that column — so a pre-migration row and its
    migrated self construct identically. An ownerless row (NULL `agent_id`)
    constructs with an empty owner and stays invisible to every scoped read.
    """
    return EpisodicMemory(
        memory_id=_text(row, "memory_id"),
        tier=MemoryTier(row["tier"]),
        content=_text(row, "content"),
        weight=float(row["weight"]),
        org_id=_text(row, "org_id"),
        team_id=_text(row, "team_id"),
        agent_id=_owner(row),
        scope=_scope(row),
        project_id=_text(row, "project_id"),
        source=_text(row, "source"),
        provenance=_row_provenance(row),
        context=_context(row["context"]),
        reinforcement_count=int(row["reinforcement_count"] or 0),
        contradiction_count=int(row["contradiction_count"] or 0),
        created_at=_moment(row["created_at"]),
        last_accessed_at=_moment(row["last_accessed_at"]),
        deleted=bool(row["deleted"]),
        decay_rate=float(row["decay_rate"]),
        shared=bool(row["shared"]),
        flagged_for_review=bool(row["flagged_for_review"]),
        run_id=_producer(row, "run_id"),
        node_run_id=_producer(row, "node_run_id"),
        attempt_id=_producer(row, "attempt_id"),
    )


def _producer(row: Any, column: str) -> str:
    """A producer column as the record holds it: `""`, never `None`.

    `row.get` rather than a subscript because both drivers' row types are
    Mappings and a `.get` that misses reads as "no producer", which is the
    truth for any row written before these columns existed (#64).
    """
    value = row.get(column)
    return str(value) if value is not None else ""
