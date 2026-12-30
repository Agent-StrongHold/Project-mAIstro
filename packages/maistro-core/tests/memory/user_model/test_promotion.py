"""Same-user self-consented promotion of episodic evidence into the user model (#1047)."""

from __future__ import annotations

import dataclasses
from dataclasses import FrozenInstanceError

import pytest

from maistro.memory.types import EpisodicMemory, MemoryScope, MemoryTier
from maistro.memory.user_model import (
    CrossUserPromotionError,
    FactState,
    InMemoryUserModelStore,
    PromotionRefusedError,
    RevisionConflictError,
    StaleEvidenceError,
    TombstonedLineageError,
    correct_fact,
    fact_key,
    forget_fact,
    promote_evidence,
)
from maistro.memory.user_model.promotion import (
    _Auditor,
    _contradicted,
    _seen,
    _stale_or_tombstoned,
)
from maistro.security.sentinel.audit import InMemoryAuditLog


def _memory(user_id: str | None, content: str, **kw: object) -> EpisodicMemory:
    fields: dict[str, object] = {
        "tier": MemoryTier.OPINION,
        "content": content,
        "user_id": user_id,
        "agent_id": "agent-1",
        "scope": MemoryScope.AGENT,
        "project_id": "proj-a",
        "run_id": "run-1",
    }
    fields.update(kw)
    return EpisodicMemory(**fields)  # type: ignore[arg-type]


def _never(_old: str, _new: str) -> bool:
    return False


def _always(_old: str, _new: str) -> bool:
    return True


async def test_same_user_promotion_audits_once_and_yields_active_fact() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    memory = _memory("alice", "prefers mirrorless cameras")

    fact = await promote_evidence(
        memory, acting_user_id="alice", store=store, audit_log=audit, workspace_id="ws-a"
    )

    assert fact.state is FactState.ACTIVE
    assert fact.owner_user_id == "alice"
    assert fact.revision == 1
    assert await store.current(fact_key("alice", memory.content)) == fact
    ref = fact.evidence[0]
    assert (ref.workspace_id, ref.project_id, ref.memory_id, ref.run_id) == (
        "ws-a",
        "proj-a",
        memory.memory_id,
        "run-1",
    )
    entries = await audit.get_entries(user_id="alice")
    assert len(entries) == 1
    entry = entries[0]
    assert (entry.boundary, entry.action, entry.verdict) == (
        "user_model",
        "promote",
        "allowed",
    )
    assert memory.content not in entry.detail
    assert [f.fact_id for f in await store.list_for_user("alice")] == [fact.fact_id]


async def test_owner_global_memory_can_be_self_promoted() -> None:
    store = InMemoryUserModelStore()
    memory = _memory(
        "alice",
        "prefers quiet rooms",
        scope=MemoryScope.GLOBAL,
        project_id="",
        shared=False,
    )

    fact = await promote_evidence(
        memory,
        acting_user_id="alice",
        store=store,
        audit_log=InMemoryAuditLog(),
        workspace_id="ws-a",
    )

    assert fact.state is FactState.ACTIVE
    assert memory.scope.type is MemoryScope.GLOBAL


async def test_shared_memory_cannot_be_self_promoted() -> None:
    memory = _memory("alice", "team note", shared=True)
    with pytest.raises(PromotionRefusedError, match="shared beyond one user"):
        await promote_evidence(
            memory,
            acting_user_id="alice",
            store=InMemoryUserModelStore(),
            audit_log=InMemoryAuditLog(),
        )


async def test_promoting_another_users_memory_is_refused_and_audited() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()

    with pytest.raises(CrossUserPromotionError):
        await promote_evidence(
            _memory("alice", "prefers mirrorless cameras"),
            acting_user_id="bob",
            store=store,
            audit_log=audit,
        )

    assert await store.list_for_user("alice") == []
    assert await store.list_for_user("bob") == []
    denied = await audit.get_entries(user_id="bob")
    assert [e.verdict for e in denied] == ["denied"]


@pytest.mark.parametrize(
    ("user_id", "acting"),
    [(None, ""), ("", ""), (None, "bob")],
)
async def test_unowned_memory_or_blank_actor_is_refused(user_id: str | None, acting: str) -> None:
    with pytest.raises(CrossUserPromotionError):
        await promote_evidence(
            _memory(user_id, "x"),
            acting_user_id=acting,
            store=InMemoryUserModelStore(),
            audit_log=InMemoryAuditLog(),
        )


@pytest.mark.parametrize(
    ("content", "overrides"),
    [
        ("prefers primes", {"scope": MemoryScope.SYSTEM, "project_id": ""}),
        ("prefers primes", {"deleted": True}),
        ("prefers primes", {"flagged_for_review": True}),
        ("   ", {}),
    ],
)
async def test_non_promotable_memory_is_refused(content: str, overrides: dict[str, object]) -> None:
    store = InMemoryUserModelStore()
    with pytest.raises(PromotionRefusedError):
        await promote_evidence(
            _memory("alice", content, **overrides),
            acting_user_id="alice",
            store=store,
            audit_log=InMemoryAuditLog(),
        )
    assert await store.list_for_user("alice") == []


async def test_colliding_statements_stay_isolated_per_user() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    a = await promote_evidence(
        _memory("alice", "prefers mirrorless cameras"),
        acting_user_id="alice",
        store=store,
        audit_log=audit,
    )
    b = await promote_evidence(
        _memory("bob", "prefers mirrorless cameras"),
        acting_user_id="bob",
        store=store,
        audit_log=audit,
    )

    assert a.lineage_id != b.lineage_id
    assert [f.fact_id for f in await store.list_for_user("bob")] == [b.fact_id]
    assert [f.fact_id for f in await store.list_for_user("alice")] == [a.fact_id]


async def test_repeat_evidence_reinforces_with_new_revision() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    first = await promote_evidence(
        _memory("alice", "prefers primes"), acting_user_id="alice", store=store, audit_log=audit
    )
    second = await promote_evidence(
        _memory("alice", "Prefers  primes", project_id="proj-b"),
        acting_user_id="alice",
        store=store,
        audit_log=audit,
    )

    assert second.lineage_id == first.lineage_id
    assert (second.revision, second.supersedes) == (2, first.fact_id)
    assert second.state is FactState.ACTIVE
    assert second.first_observed == first.first_observed
    assert second.last_reinforced >= first.last_reinforced
    assert [r.project_id for r in second.evidence] == ["proj-a", "proj-b"]
    assert second.confidence > first.confidence


async def test_contradiction_moves_fact_under_review_without_overwrite() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    original = await promote_evidence(
        _memory("alice", "prefers primes"),
        acting_user_id="alice",
        store=store,
        audit_log=audit,
        contradiction_fn=_never,
    )

    reviewed = await promote_evidence(
        _memory("alice", "hates prime lenses"),
        acting_user_id="alice",
        store=store,
        audit_log=audit,
        contradiction_fn=_always,
    )

    assert reviewed.lineage_id == original.lineage_id
    assert reviewed.state is FactState.UNDER_REVIEW
    assert (reviewed.revision, reviewed.supersedes) == (2, original.fact_id)
    assert reviewed.statement == original.statement
    history = await store.history(original.lineage_id)
    assert history[0] == dataclasses.replace(original, state=FactState.SUPERSEDED)
    assert len(await store.list_for_user("alice")) == 1
    assert [e.action for e in await audit.get_entries(user_id="alice")] == [
        "flag_for_review",
        "promote",
    ]


async def test_correction_appends_revision_with_provenance() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    original = await promote_evidence(
        _memory("alice", "prefers primes"), acting_user_id="alice", store=store, audit_log=audit
    )

    corrected = await correct_fact(
        original.lineage_id,
        acting_user_id="alice",
        statement="prefers zooms for travel",
        reason="changed my kit",
        store=store,
        audit_log=audit,
    )

    assert (corrected.revision, corrected.supersedes) == (2, original.fact_id)
    assert corrected.state is FactState.ACTIVE
    assert corrected.statement == "prefers zooms for travel"
    assert corrected.correction is not None
    assert (corrected.correction.corrected_by, corrected.correction.reason) == (
        "alice",
        "changed my kit",
    )
    assert (await store.history(original.lineage_id))[0].statement == "prefers primes"

    with pytest.raises(StaleEvidenceError):
        await promote_evidence(
            _memory("alice", "prefers primes"),
            acting_user_id="alice",
            store=store,
            audit_log=audit,
        )
    with pytest.raises(KeyError):
        await correct_fact(
            original.lineage_id,
            acting_user_id="bob",
            statement="x",
            reason="y",
            store=store,
            audit_log=audit,
        )
    with pytest.raises(KeyError):
        await correct_fact(
            "missing",
            acting_user_id="alice",
            statement="x",
            reason="y",
            store=store,
            audit_log=audit,
        )


async def test_tombstoned_fact_cannot_be_recreated_by_promotion() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    fact = await promote_evidence(
        _memory("alice", "prefers primes"), acting_user_id="alice", store=store, audit_log=audit
    )

    await forget_fact(
        fact.lineage_id, acting_user_id="alice", reason="forget this", store=store, audit_log=audit
    )

    with pytest.raises(TombstonedLineageError):
        await promote_evidence(
            _memory("alice", "prefers primes"),
            acting_user_id="alice",
            store=store,
            audit_log=audit,
        )
    with pytest.raises(TombstonedLineageError):
        await correct_fact(
            fact.lineage_id,
            acting_user_id="alice",
            statement="x",
            reason="y",
            store=store,
            audit_log=audit,
        )
    assert [(e.action, e.verdict) for e in await audit.get_entries(user_id="alice")] == [
        ("correct", "denied"),
        ("promote", "denied"),
        ("forget", "allowed"),
        ("promote", "allowed"),
    ]


async def test_forgetting_a_corrected_fact_blocks_both_wordings_and_any_kind() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    fact = await promote_evidence(
        _memory("alice", "likes cats"), acting_user_id="alice", store=store, audit_log=audit
    )
    await correct_fact(
        fact.lineage_id,
        acting_user_id="alice",
        statement="likes dogs",
        reason="r",
        store=store,
        audit_log=audit,
    )
    await forget_fact(
        fact.lineage_id, acting_user_id="alice", reason="r", store=store, audit_log=audit
    )

    for statement, kind in [("likes dogs", "preference"), ("likes cats", "habit")]:
        with pytest.raises(TombstonedLineageError):
            await promote_evidence(
                _memory("alice", statement),
                acting_user_id="alice",
                store=store,
                audit_log=audit,
                kind=kind,
            )
    assert await store.list_for_user("alice") == []


async def test_replaying_the_same_memory_is_a_no_op() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    memory = _memory("alice", "prefers primes")
    first = await promote_evidence(memory, acting_user_id="alice", store=store, audit_log=audit)
    again = await promote_evidence(memory, acting_user_id="alice", store=store, audit_log=audit)

    assert again == first
    assert len(await audit.get_entries(user_id="alice")) == 1


async def test_repeat_contradiction_extends_review_instead_of_forking() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    original = await promote_evidence(
        _memory("alice", "prefers primes"), acting_user_id="alice", store=store, audit_log=audit
    )
    contra = _memory("alice", "hates prime lenses")
    kw = {
        "acting_user_id": "alice",
        "store": store,
        "audit_log": audit,
        "contradiction_fn": _always,
    }
    flagged = await promote_evidence(contra, **kw)  # type: ignore[arg-type]
    replay = await promote_evidence(contra, **kw)  # type: ignore[arg-type]
    more = await promote_evidence(_memory("alice", "avoids primes"), **kw)  # type: ignore[arg-type]

    assert replay == flagged
    assert more.lineage_id == original.lineage_id
    assert (more.revision, more.state) == (3, FactState.UNDER_REVIEW)
    assert len(await store.list_for_user("alice")) == 1


async def test_failed_append_is_audited_as_denied() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    cats = await promote_evidence(
        _memory("alice", "likes cats"), acting_user_id="alice", store=store, audit_log=audit
    )
    await promote_evidence(
        _memory("alice", "likes dogs"), acting_user_id="alice", store=store, audit_log=audit
    )

    with pytest.raises(RevisionConflictError):
        await correct_fact(
            cats.lineage_id,
            acting_user_id="alice",
            statement="Likes dogs",
            reason="r",
            store=store,
            audit_log=audit,
        )

    latest = (await audit.get_entries(user_id="alice"))[:2]
    assert [(e.action, e.verdict) for e in latest] == [
        ("correct", "denied"),
        ("correct", "allowed"),
    ]


async def test_correction_needs_a_statement_and_refusals_are_audited() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    with pytest.raises(ValueError, match="forget_fact"):
        await correct_fact(
            "x",
            acting_user_id="alice",
            statement="  ",
            reason="r",
            store=store,
            audit_log=audit,
        )
    with pytest.raises(KeyError):
        await forget_fact(
            "missing", acting_user_id="alice", reason="r", store=store, audit_log=audit
        )
    assert [(e.action, e.verdict) for e in await audit.get_entries(user_id="alice")] == [
        ("forget", "denied")
    ]


async def test_promotion_mutation_contracts() -> None:
    store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()

    # L46: _Auditor is frozen
    aud = _Auditor(audit, "alice")
    with pytest.raises(FrozenInstanceError):
        aud.acting_user_id = "bob"  # type: ignore[misc]

    # L55, L156, L244, L273: keyword-only separators (*,)
    with pytest.raises(TypeError):
        await aud.record("a", "d", "allowed")  # type: ignore[misc]
    with pytest.raises(TypeError):
        await promote_evidence(_memory("alice", "x"), "alice", store, audit)  # type: ignore[misc]
    with pytest.raises(TypeError):
        await correct_fact("lin", "alice", "stmt", "r", store, audit)  # type: ignore[misc]
    with pytest.raises(TypeError):
        await forget_fact("lin", "alice", "r", store, audit)  # type: ignore[misc]

    # L66 (agent_id preserved), L95 (non-interned user_id), L101 (MemoryScope.USER allowed!)
    alice_copy = "".join(["al", "ice"])
    m1 = _memory(
        "alice",
        "prefers dark mode",
        agent_id="agent-7",
        scope=MemoryScope.USER,
    )
    f1 = await promote_evidence(m1, acting_user_id=alice_copy, store=store, audit_log=audit)
    assert f1.owner_user_id == "alice"
    assert (await audit.get_entries(user_id="alice"))[0].agent_id == "agent-7"

    # L124 (_seen with non-interned memory_id)
    assert _seen(f1, "".join([m1.memory_id[:4], m1.memory_id[4:]])) is True

    # L41 & L202: REINFORCE_STEP=0.1 and min(1.0, head.confidence + REINFORCE_STEP)
    # Seed a rev-1 fact at confidence=0.5 -> reinforce -> exactly 0.6 (kills 1.1, /, //, **)
    m_low = _memory("alice", "uses vim")
    f_low = await promote_evidence(m_low, acting_user_id="alice", store=store, audit_log=audit)
    f_half = dataclasses.replace(
        f_low, fact_id="f-half", revision=2, supersedes=f_low.fact_id, confidence=0.5
    )
    await store.append_revision(f_half)
    f_reinf = await promote_evidence(
        _memory("alice", "uses vim"), acting_user_id="alice", store=store, audit_log=audit
    )
    assert f_reinf.confidence == pytest.approx(0.6)
    # Cap at 1.0 (kills min(2.0, ...))
    f_high = dataclasses.replace(
        f_reinf, fact_id="f-high", revision=4, supersedes=f_reinf.fact_id, confidence=0.95
    )
    await store.append_revision(f_high)
    f_capped = await promote_evidence(
        _memory("alice", "uses vim"), acting_user_id="alice", store=store, audit_log=audit
    )
    assert f_capped.confidence == pytest.approx(1.0)

    # L260 (revision = head.revision + 1 on rev >= 2 -> kills << 1) & L264 (confidence=1.0 -> kills 0.0)
    # & L233 (non-interned acting_user_id succeeds; foreign owner "zzz" > "aaa" still refused)
    corrected = await correct_fact(
        f_capped.lineage_id,
        acting_user_id="".join(["al", "ice"]),
        statement="aaa corrected",
        reason="fix",
        store=store,
        audit_log=audit,
    )
    assert corrected.revision == f_capped.revision + 1
    assert corrected.confidence == pytest.approx(1.0)

    # Foreign owner "zzz" vs acting "aaa" ("zzz" > "aaa" -> kills NotEq_Lt on L233)
    f_zzz = await promote_evidence(
        _memory("zzz", "zzz fact"), acting_user_id="zzz", store=store, audit_log=audit
    )
    with pytest.raises(KeyError):
        await correct_fact(
            f_zzz.lineage_id,
            acting_user_id="aaa",
            statement="hijack",
            reason="r",
            store=store,
            audit_log=audit,
        )

    # L117: _stale_or_tombstoned: corrected "aaa corrected" vs stale "zzz stale" ("aaa" < "zzz" kills Gt/GtE)
    # AND equal non-interned statement is NOT stale (kills NotEq_IsNot)
    key_vim = fact_key("alice", "uses vim")
    err_stale = await _stale_or_tombstoned(store, key_vim, "zzz stale")
    assert isinstance(err_stale, StaleEvidenceError)
    assert await _stale_or_tombstoned(store, key_vim, "".join(["aaa ", "corrected"])) is None

    # L136 (_contradicted excludes non-active/non-under_review facts even when fn returns True)
    f_dead = await promote_evidence(
        _memory("bob", "bob old fact"), acting_user_id="bob", store=store, audit_log=audit
    )
    await forget_fact(
        f_dead.lineage_id, acting_user_id="bob", reason="bye", store=store, audit_log=audit
    )
    assert await _contradicted(store, "bob", "anything", _always) == []
    # L136 (and -> or): ACTIVE fact with fn returning False must NOT be flagged as contradicted
    await promote_evidence(
        _memory("bob", "bob live fact"), acting_user_id="bob", store=store, audit_log=audit
    )
    assert await _contradicted(store, "bob", "unrelated", lambda _a, _b: False) == []

    # L91 (auditor.write returns facts[0]) & L209 (returns contradicted[0] when all already seen)
    store2 = InMemoryUserModelStore()
    audit2 = InMemoryAuditLog()
    c1 = await promote_evidence(
        _memory("cara", "fact one"), acting_user_id="cara", store=store2, audit_log=audit2
    )
    c2 = await promote_evidence(
        _memory("cara", "fact two"), acting_user_id="cara", store=store2, audit_log=audit2
    )
    contra_mem = _memory("cara", "contradicts both")
    flagged = await promote_evidence(
        contra_mem,
        acting_user_id="cara",
        store=store2,
        audit_log=audit2,
        contradiction_fn=_always,
    )
    assert flagged.lineage_id == c1.lineage_id  # L91: facts[0], not facts[-1]
    assert c2.lineage_id != c1.lineage_id
    replayed = await promote_evidence(
        contra_mem,
        acting_user_id="cara",
        store=store2,
        audit_log=audit2,
        contradiction_fn=_always,
    )
    assert replayed.lineage_id == c1.lineage_id  # L209: contradicted[0], not contradicted[-1]
