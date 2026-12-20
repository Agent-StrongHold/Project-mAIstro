"""InMemoryUserModelStore: revision lineage, owner isolation, tombstones (#1047)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from maistro.memory.user_model import (
    Correction,
    EvidenceRef,
    FactSensitivity,
    FactState,
    InMemoryUserModelStore,
    RevisionConflictError,
    TombstonedLineageError,
    UserModelFact,
    fact_key,
)
from maistro.memory.user_model.store import _check_follows
from maistro.protocols.memory import UserModelStore


def _fact(owner: str, statement: str, **overrides: object) -> UserModelFact:
    lineage = fact_key(owner, statement)
    base = UserModelFact(
        lineage_id=lineage,
        revision=1,
        supersedes=None,
        owner_user_id=owner,
        kind="preference",
        statement=statement,
    )
    return dataclasses.replace(base, **overrides)  # type: ignore[arg-type]


def test_store_satisfies_protocol() -> None:
    assert isinstance(InMemoryUserModelStore(), UserModelStore)


def test_fact_key_is_owner_bound_and_normalized() -> None:
    assert fact_key("u1", "Likes  Cameras") == fact_key("u1", "likes cameras")
    assert fact_key("u1", "likes cameras") != fact_key("u2", "likes cameras")


def test_fact_rejects_malformed_values() -> None:
    with pytest.raises(ValueError, match="owner_user_id"):
        _fact("", "x")
    with pytest.raises(ValueError, match="confidence"):
        _fact("u1", "x", confidence=1.5)
    with pytest.raises(ValueError, match="revision"):
        _fact("u1", "x", revision=0)
    with pytest.raises(ValueError, match="supersedes"):
        _fact("u1", "x", revision=2)
    now = datetime.now(UTC)
    with pytest.raises(ValueError, match="valid_until"):
        _fact("u1", "x", valid_from=now, valid_until=now - timedelta(days=1))
    with pytest.raises(ValueError, match="timezone-aware"):
        _fact("u1", "x", valid_from=datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="first_observed"):
        _fact("u1", "x", first_observed=now, last_observed=now - timedelta(seconds=1))
    with pytest.raises(ValueError, match="first_observed"):
        _fact(
            "u1",
            "x",
            first_observed=now,
            last_observed=now,
            last_reinforced=now - timedelta(seconds=1),
        )
    with pytest.raises(TypeError, match="reusable"):
        _fact("u1", "x", reusable="yes")
    with pytest.raises(ValueError, match="persona_hints"):
        _fact("u1", "x", persona_hints=("photographer", " "))
    with pytest.raises(ValueError, match="corrected_by"):
        Correction(corrected_by=" ", reason="r")
    with pytest.raises(ValueError, match="corrected_at"):
        Correction(corrected_by="u1", reason="r", corrected_at=datetime(2026, 1, 1))


def test_fact_rehydrates_enum_strings_from_durable_rows() -> None:
    fact = _fact("u1", "x", state="under_review", sensitivity="sensitive")
    assert fact.state is FactState.UNDER_REVIEW
    assert fact.sensitivity is FactSensitivity.SENSITIVE
    with pytest.raises(ValueError):
        _fact("u1", "x", sensitivity="public")


async def test_append_and_read_current_revision() -> None:
    store = InMemoryUserModelStore()
    first = _fact("u1", "likes cameras")
    await store.append_revision(first)
    second = dataclasses.replace(
        first, fact_id="f2", revision=2, supersedes=first.fact_id, confidence=0.8
    )
    await store.append_revision(second)

    current = await store.current(first.lineage_id)
    assert current is not None
    assert current.fact_id == "f2"
    history = await store.history(first.lineage_id)
    assert [f.revision for f in history] == [1, 2]
    assert await store.current("missing") is None


async def test_append_rejects_out_of_order_revision() -> None:
    store = InMemoryUserModelStore()
    first = _fact("u1", "likes cameras")
    await store.append_revision(first)
    with pytest.raises(RevisionConflictError):
        await store.append_revision(first)
    stale = dataclasses.replace(first, fact_id="f3", revision=2, supersedes="not-current")
    with pytest.raises(RevisionConflictError):
        await store.append_revision(stale)
    foreign = dataclasses.replace(
        first, fact_id="f4", revision=2, supersedes=first.fact_id, owner_user_id="u2"
    )
    with pytest.raises(RevisionConflictError):
        await store.append_revision(foreign)


async def test_list_for_user_never_returns_other_owner_facts() -> None:
    store = InMemoryUserModelStore()
    await store.append_revision(_fact("alice", "likes cameras"))
    await store.append_revision(_fact("bob", "likes cameras"))

    bob = await store.list_for_user("bob")
    assert [f.owner_user_id for f in bob] == ["bob"]
    assert await store.list_for_user("") == []
    assert await store.list_for_user("carol") == []


async def test_tombstone_hides_lineage_purges_content_and_blocks_recreation() -> None:
    store = InMemoryUserModelStore()
    fact = _fact(
        "u1",
        "likes cameras",
        evidence=(EvidenceRef(workspace_id="ws-a", memory_id="m1"),),
        persona_hints=("photographer",),
    )
    await store.append_revision(fact)

    tomb = await store.tombstone(fact.lineage_id, acting_user_id="u1", reason="user deleted")
    assert (tomb.evidence, tomb.persona_hints) == ((), ())

    assert tomb.state is FactState.TOMBSTONED
    assert tomb.statement == ""
    assert tomb.correction is not None
    assert tomb.correction.corrected_by == "u1"
    assert await store.is_tombstoned(fact.lineage_id)
    assert await store.list_for_user("u1") == []
    assert [f.statement for f in await store.history(fact.lineage_id)] == [""]
    with pytest.raises(TombstonedLineageError):
        await store.append_revision(fact)


async def test_tombstone_unknown_or_foreign_lineage_is_refused() -> None:
    store = InMemoryUserModelStore()
    fact = _fact("u1", "likes cameras")
    await store.append_revision(fact)
    with pytest.raises(KeyError):
        await store.tombstone("missing", acting_user_id="u1", reason="x")
    with pytest.raises(KeyError):
        await store.tombstone(fact.lineage_id, acting_user_id="u2", reason="x")
    assert not await store.is_tombstoned(fact.lineage_id)


async def test_tombstone_blocks_every_statement_the_lineage_held() -> None:
    store = InMemoryUserModelStore()
    first = _fact("u1", "likes cats")
    await store.append_revision(first)
    await store.append_revision(
        dataclasses.replace(
            first, fact_id="f2", revision=2, supersedes=first.fact_id, statement="likes dogs"
        )
    )
    assert (await store.current(fact_key("u1", "likes cats"))) == (
        await store.current(fact_key("u1", "likes dogs"))
    )

    await store.tombstone(first.lineage_id, acting_user_id="u1", reason="forget")

    assert await store.is_tombstoned(fact_key("u1", "likes dogs"))
    assert await store.is_tombstoned(fact_key("u1", "likes cats"))
    with pytest.raises(TombstonedLineageError):
        await store.append_revision(_fact("u1", "likes dogs", lineage_id="fresh"))


async def test_a_statement_belongs_to_one_lineage() -> None:
    store = InMemoryUserModelStore()
    await store.append_revision(_fact("u1", "likes cats"))
    with pytest.raises(RevisionConflictError):
        await store.append_revision(_fact("u1", "Likes cats", lineage_id="other"))


async def test_store_mutation_contracts_multi_revision_and_comparisons() -> None:
    # 3-revision lineage: kills history[-1] vs -0 / not 1 / 1 / +1 across L44, L46, L53, L62, L64, L72, L74
    store = InMemoryUserModelStore()
    mid_owner = "".join(["m", "id_owner"])
    f1 = _fact(mid_owner, "prefers dark mode", fact_id="f-100")
    await store.append_revision(f1)
    # Non-interned equal lineage_id, supersedes, owner_user_id with SAME statement
    # (so claimed_by is fetched from self._keys[key] != fact.lineage_id object identity -> kills L41/L101/L105 NotEq_IsNot)
    f2 = dataclasses.replace(
        f1,
        lineage_id="".join([f1.lineage_id[:4], f1.lineage_id[4:]]),
        fact_id="f-200",
        revision=2,
        supersedes="".join(["f-", "100"]),
        owner_user_id="".join(["m", "id_owner"]),
        statement="prefers dark mode",
    )
    await store.append_revision(f2)
    # rev 3 after rev 2: head.revision=2 -> 2+1=3 != 2<<1=4 (kills L101 Add_LShift)
    f3 = dataclasses.replace(
        f2,
        fact_id="f-300",
        revision=3,
        supersedes="f-200",
        statement="prefers dark mode v3",
    )
    await store.append_revision(f3)

    hist = await store.history(f1.lineage_id)
    assert [h.revision for h in hist] == [1, 2, 3]
    assert [h.state for h in hist] == [
        FactState.SUPERSEDED,
        FactState.SUPERSEDED,
        f3.state,
    ]
    cur = await store.current(f1.lineage_id)
    assert cur is not None and cur.fact_id == "f-300"

    # L62, L64 (Eq_GtE, Eq_Is, history[-1]): add second user whose id > mid_owner
    await store.append_revision(_fact("zzz_owner", "other fact"))
    listed = await store.list_for_user("".join(["m", "id_owner"]))
    assert [f.fact_id for f in listed] == ["f-300"]

    # L41 NotEq_Lt (claimed_by > fact.lineage_id)
    with pytest.raises(RevisionConflictError):
        await store.append_revision(_fact(mid_owner, "prefers dark mode v3", lineage_id="0000"))

    # L98 NotEq_Lt (new lineage starting at rev 2) & L98 NotEq_Gt (rev 0 via object.__setattr__)
    with pytest.raises(RevisionConflictError):
        await store.append_revision(
            _fact(mid_owner, "brand new stmt", revision=2, supersedes="f-0")
        )
    zero_rev = _fact(mid_owner, "zero rev stmt")
    object.__setattr__(zero_rev, "revision", 0)
    with pytest.raises(RevisionConflictError):
        await store.append_revision(zero_rev)

    # L101 NotEq_Gt (revision < head+1), NotEq_Lt (revision > head+1), supersedes < head.fact_id
    with pytest.raises(RevisionConflictError):
        await store.append_revision(
            dataclasses.replace(f3, fact_id="f-bad1", revision=2, supersedes="f-300")
        )
    with pytest.raises(RevisionConflictError):
        await store.append_revision(
            dataclasses.replace(f3, fact_id="f-bad2", revision=5, supersedes="f-300")
        )
    with pytest.raises(RevisionConflictError):
        await store.append_revision(
            dataclasses.replace(f3, fact_id="f-bad3", revision=4, supersedes="000")
        )
    # L101 NotEq_IsNot on non-cached int (>256)
    hi_head = dataclasses.replace(f3, revision=256)
    hi_next = dataclasses.replace(f3, revision=int("257"), supersedes="f-300")
    _check_follows(hi_head, hi_next)

    # L105 NotEq_Gt (fact.owner_user_id < head.owner_user_id)
    with pytest.raises(RevisionConflictError):
        await store.append_revision(
            dataclasses.replace(
                f3, fact_id="f-bad4", revision=4, supersedes="f-300", owner_user_id="aaa_owner"
            )
        )

    # L68 Mul_Div (keyword-only args on tombstone)
    with pytest.raises(TypeError):
        await store.tombstone(f1.lineage_id, mid_owner, "reason")  # type: ignore[misc]

    # L72 NotEq_Lt (history[-1].owner_user_id > acting_user_id)
    with pytest.raises(KeyError):
        await store.tombstone(f1.lineage_id, acting_user_id="aaa_owner", reason="wrong")

    # L72 NotEq_IsNot (non-interned acting_user_id) & L80 (rev 3 -> 4, kills +2 and <<1)
    tomb = await store.tombstone(
        f1.lineage_id, acting_user_id="".join(["m", "id_owner"]), reason="user_erase"
    )
    assert tomb.revision == 4
    assert tomb.supersedes == "f-300"
