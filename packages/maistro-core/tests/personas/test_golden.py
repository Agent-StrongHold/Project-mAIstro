"""GoldenRecord store tests (SPEC-192 Stage 2, P1)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest

from maistro.personas.golden import (
    EvidencedCriterion,
    GoldenRecord,
    GoldenRecordDiff,
    GoldenRecordStore,
    InMemoryGoldenRecordStore,
    SourceEvidence,
    diff_records,
    signoff_report,
)


def _source(url: str = "https://example.com/a") -> SourceEvidence:
    return SourceEvidence(url=url, title="t", full_text="x" * 100, fetch_ts=datetime.now(UTC))


def _criterion(name: str, weight: int = 10) -> EvidencedCriterion:
    return EvidencedCriterion(
        name=name,
        weight=weight,
        check={"op": "keywords_any", "words": [name]},
        evidence=["https://example.com/a"],
    )


def test_store_satisfies_protocol() -> None:
    assert isinstance(InMemoryGoldenRecordStore(), GoldenRecordStore)


async def test_save_versions_and_supersedes() -> None:
    store = InMemoryGoldenRecordStore()
    v1 = await store.save("p", [_source()], [_criterion("a")])
    v2 = await store.save("p", [_source()], [_criterion("a"), _criterion("b")])
    assert (v1.version, v1.supersedes) == (1, None)
    assert (v2.version, v2.supersedes) == (2, 1)
    # never deleted
    assert await store.get_version("p", 1) is v1
    assert await store.get_latest("p") is v2
    assert await store.list_versions("p") == [1, 2]


async def test_missing_persona() -> None:
    store = InMemoryGoldenRecordStore()
    assert await store.get_latest("nope") is None
    assert await store.get_version("nope", 1) is None
    assert await store.list_versions("nope") == []


async def test_diff_surfaces_added_removed_changed() -> None:
    store = InMemoryGoldenRecordStore()
    v1 = await store.save("p", [], [_criterion("keep"), _criterion("drop"), _criterion("tune", 10)])
    v2 = await store.save("p", [], [_criterion("keep"), _criterion("new"), _criterion("tune", 30)])
    diff = diff_records(v1, v2)
    assert diff.added == ["new"]
    assert diff.removed == ["drop"]
    assert diff.changed == ["tune"]
    assert diff.has_changes
    assert (diff.old_version, diff.new_version) == (1, 2)


async def test_diff_against_none_is_all_added() -> None:
    store = InMemoryGoldenRecordStore()
    v1 = await store.save("p", [], [_criterion("a")])
    diff = diff_records(None, v1)
    assert diff.added == ["a"]
    assert diff.old_version is None


async def test_diff_no_changes() -> None:
    store = InMemoryGoldenRecordStore()
    v1 = await store.save("p", [], [_criterion("a")])
    v2 = await store.save("p", [], [_criterion("a")])
    assert diff_records(v1, v2).has_changes is False


async def test_golden_mutation_contracts() -> None:
    # L28/L38/L49/L61 frozen=True & L46 needs_review default False
    now = datetime.now(UTC)
    src = SourceEvidence(url="https://example.com", title="T", full_text="body", fetch_ts=now)
    with pytest.raises(FrozenInstanceError):
        src.title = "x"  # type: ignore[misc]
    crit = EvidencedCriterion(name="c1", weight=10, check={"kind": "x"})
    assert crit.needs_review is False
    with pytest.raises(FrozenInstanceError):
        crit.weight = 99  # type: ignore[misc]
    rec = GoldenRecord(persona_id="p", version=1, sources=[src], criteria=[crit], created_at=now)
    with pytest.raises(FrozenInstanceError):
        rec.version = 2  # type: ignore[misc]
    diff_added = GoldenRecordDiff(persona_id="p", old_version=None, new_version=1, added=["a"])
    with pytest.raises(FrozenInstanceError):
        diff_added.new_version = 9  # type: ignore[misc]

    # L74 has_changes: each single non-empty list triggers True (kills both or -> and)
    assert diff_added.has_changes is True
    assert (
        GoldenRecordDiff(persona_id="p", old_version=1, new_version=2, removed=["r"]).has_changes
        is True
    )
    assert (
        GoldenRecordDiff(persona_id="p", old_version=1, new_version=2, changed=["c"]).has_changes
        is True
    )

    # L87 diff_records detects weight decrease (old > new, kills != -> <)
    store = InMemoryGoldenRecordStore()
    v1 = await store.save("p", [src], [_criterion("c1", 50)])
    v2 = await store.save("p", [src], [_criterion("c1", 10)])
    assert diff_records(v1, v2).changed == ["c1"]

    # L182/L186 signoff_report: empty store (latest is None), single version (supersedes is None), two versions (supersedes is not None)
    empty = await signoff_report(store, "missing")
    assert empty == {"persona_id": "missing", "versions": [], "latest": None}

    solo_store = InMemoryGoldenRecordStore()
    await solo_store.save("solo", [src], [_criterion("c1", 10)])
    solo_rep = await signoff_report(solo_store, "solo")
    assert solo_rep["latest"] == 1
    assert solo_rep["added"] == ["c1"]
    assert solo_rep["changed"] == []

    two_rep = await signoff_report(store, "p")
    assert two_rep["latest"] == 2
    assert two_rep["changed"] == ["c1"]
    assert two_rep["added"] == []
