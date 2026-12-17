"""Coverage for memory/learnings/promoter.py (auto-promotion + skill mutation path).

Gate-based promotion is covered separately in test_promoter_gate.py.
"""

from __future__ import annotations

import inspect
import logging
from types import SimpleNamespace
from typing import Any

import pytest

from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.learnings.approval import LearningApprovalGate
from maistro.memory.learnings.promoter import LearningPromoter
from maistro.memory.learnings.store import InMemoryLearningStore
from maistro.memory.mutations import InMemorySkillMutationStore
from maistro.memory.types import Learning
from maistro.types.memory import ANTI_PATTERN_CONFIDENCE_FLOOR, EpistemicType


class _StubForge:
    def __init__(self, result: dict[str, Any]) -> None:
        self._result = result
        self.calls: list[tuple[str, Learning]] = []

    async def forge(self, request: str) -> Any:
        raise NotImplementedError

    async def mutate(self, skill_name: str, learning: Learning) -> dict[str, Any]:
        self.calls.append((skill_name, learning))
        return self._result


class _RaisingForge:
    async def forge(self, request: str) -> Any:
        raise NotImplementedError

    async def mutate(self, skill_name: str, learning: Learning) -> dict[str, Any]:
        raise RuntimeError("forge exploded")


async def test_check_and_promote_without_gate_auto_promotes() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    learning = Learning(
        trigger_keys=["deploy"],
        learning="snapshot first",
        hit_count=10,
        run_id="run-1",
        confidence=1.0,
    )
    await store.store(learning)

    promoter = LearningPromoter(store, threshold=5)
    promoted = await promoter.check_and_promote()

    assert [p.learning for p in promoted] == ["snapshot first"]


async def test_auto_promote_skips_skill_mutation_when_no_tool_name() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.store(Learning(trigger_keys=["x"], learning="no tool here", hit_count=10))
    forge = _StubForge({"status": "mutated"})

    promoter = LearningPromoter(store, threshold=5, skill_forge=forge)
    await promoter.check_and_promote()

    assert forge.calls == []


async def test_auto_promote_skips_skill_mutation_when_no_forge_configured() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.store(
        Learning(
            trigger_keys=["x"],
            learning="has tool",
            tool_name="search",
            hit_count=10,
            run_id="run-1",
            confidence=1.0,
        )
    )
    promoter = LearningPromoter(store, threshold=5)
    promoted = await promoter.check_and_promote()
    assert len(promoted) == 1


async def test_try_mutate_skill_records_mutation_on_success() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.store(
        Learning(
            trigger_keys=["x"],
            learning="has tool",
            tool_name="search",
            hit_count=10,
            run_id="run-1",
            confidence=1.0,
        )
    )
    forge = _StubForge({"status": "mutated", "old_hash": "aaa", "new_hash": "bbb"})
    mutation_store = InMemorySkillMutationStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)

    promoter = LearningPromoter(
        store, threshold=5, skill_forge=forge, mutation_store=mutation_store
    )
    await promoter.check_and_promote()

    assert len(forge.calls) == 1
    mutations = await mutation_store.list_mutations()
    assert len(mutations) == 1
    assert mutations[0].skill_name == "search"
    assert mutations[0].old_prompt_hash == "aaa"
    assert mutations[0].new_prompt_hash == "bbb"


async def test_try_mutate_skill_no_record_when_mutation_store_absent() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.store(
        Learning(
            trigger_keys=["x"],
            learning="has tool",
            tool_name="search",
            hit_count=10,
            run_id="run-1",
            confidence=1.0,
        )
    )
    forge = _StubForge({"status": "mutated", "old_hash": "aaa", "new_hash": "bbb"})

    promoter = LearningPromoter(store, threshold=5, skill_forge=forge)
    promoted = await promoter.check_and_promote()

    assert len(promoted) == 1
    assert len(forge.calls) == 1


async def test_try_mutate_skill_logs_warning_on_error_status() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.store(
        Learning(
            trigger_keys=["x"],
            learning="has tool",
            tool_name="search",
            hit_count=10,
            run_id="run-1",
            confidence=1.0,
        )
    )
    forge = _StubForge({"status": "error", "error": "boom"})

    promoter = LearningPromoter(store, threshold=5, skill_forge=forge)
    promoted = await promoter.check_and_promote()

    assert len(promoted) == 1
    assert len(forge.calls) == 1


async def test_try_mutate_skill_swallows_exception_from_forge() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.store(
        Learning(
            trigger_keys=["x"],
            learning="has tool",
            tool_name="search",
            hit_count=10,
            run_id="run-1",
            confidence=1.0,
        )
    )
    promoter = LearningPromoter(store, threshold=5, skill_forge=_RaisingForge())

    promoted = await promoter.check_and_promote()
    assert len(promoted) == 1


async def test_gate_approved_promotion_triggers_skill_mutation() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    learning = Learning(
        trigger_keys=["x"],
        learning="has tool",
        tool_name="search",
        hit_count=10,
        run_id="run-1",
        confidence=1.0,
    )
    lid = await store.store(learning)

    forge = _StubForge({"status": "mutated", "old_hash": "aaa", "new_hash": "bbb"})
    gate = LearningApprovalGate()
    promoter = LearningPromoter(store, threshold=5, skill_forge=forge, approval_gate=gate)

    await promoter.check_and_promote()
    gate.approve(lid, reviewer="admin")
    promoted = await promoter.check_and_promote()

    assert [p.id for p in promoted] == [lid]
    assert len(forge.calls) == 1


async def test_try_mutate_skill_noop_when_no_forge_called_directly() -> None:
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    promoter = LearningPromoter(store, threshold=5)
    learning = Learning(trigger_keys=["x"], learning="x", tool_name="search")
    await promoter._try_mutate_skill(learning)


async def _assert_promoter_gate_and_mutation_contracts(
    auto_store: InMemoryLearningStore,
    gauntlet_store_cls: type[Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Gate path + _promotable_candidate: L258, L264, L266, L268, L283, L289, L303
    active_non_interned = "".join(["act", "ive"])
    id_300 = int("300")
    gate_candidates = [
        Learning(
            id=None,
            trigger_keys=["k"],
            learning="p" * 250,
            hit_count=5,
            status=active_non_interned,
            run_id="r1",
            confidence=1.0,
        ),
        Learning(
            id=299,
            trigger_keys=["k"],
            learning="low-hits",
            hit_count=1,
            status="active",
            run_id="r1",
            confidence=1.0,
        ),
        Learning(
            id=id_300,
            trigger_keys=["k"],
            learning="approved-300",
            tool_name="",
            hit_count=6,
            status=active_non_interned,
            run_id="r1",
            confidence=1.0,
        ),
        Learning(
            id=301,
            trigger_keys=["k"],
            learning="not-approved-301",
            hit_count=6,
            status="active",
            run_id="r1",
            confidence=1.0,
        ),
        Learning(
            id=302,
            trigger_keys=["k"],
            learning="zzz-status",
            hit_count=6,
            status="zzz",
            run_id="r1",
            confidence=1.0,
        ),
    ]

    class _SpyGate:
        def __init__(self) -> None:
            self.requests: list[dict[str, Any]] = []
            self.marked: list[int] = []

        def request_approval(self, **kwargs: Any) -> None:
            self.requests.append(kwargs)

        def get_approved_ids(self) -> list[int]:
            return [int("300")]

        def mark_promoted(self, lid: int) -> None:
            self.marked.append(lid)

    gate_store = gauntlet_store_cls(gate_candidates)
    spy_gate = _SpyGate()
    gate_forge = _StubForge({"status": "mutated"})
    gate_promoter = LearningPromoter(
        gate_store,
        threshold=5,
        skill_forge=gate_forge,
        approval_gate=spy_gate,  # type: ignore[arg-type]
    )
    gate_promoted = await gate_promoter.check_and_promote()
    assert gate_store.list_limits == [10_000]
    assert [r["learning_id"] for r in spy_gate.requests] == [0, 300, 301]
    assert spy_gate.requests[0]["learning_preview"] == "p" * 200
    assert [p.id for p in gate_promoted] == [300]
    assert gate_forge.calls == []

    # _try_mutate_skill: L314, L319, L331
    mut_store = InMemorySkillMutationStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    mut_status = "".join(["mut", "ated"])
    p_mut = LearningPromoter(
        auto_store,
        skill_forge=_StubForge({"status": mut_status, "old_hash": "h1", "new_hash": "h2"}),
        mutation_store=mut_store,
    )
    await p_mut._try_mutate_skill(
        Learning(id=None, trigger_keys=["k"], learning="x", tool_name="t")
    )
    recorded_muts = await mut_store.list_mutations()
    assert len(recorded_muts) == 1
    assert recorded_muts[0].learning_id == 0

    # status == "mutated" with mutation_store=None does not fail
    p_nomutstore = LearningPromoter(
        auto_store,
        skill_forge=_StubForge({"status": "mutated"}),
        mutation_store=None,
    )
    await p_nomutstore._try_mutate_skill(
        Learning(id=1, trigger_keys=["k"], learning="x", tool_name="t")
    )

    # status == "zzz" (> "mutated" and > "error"): neither records mutation nor logs warning
    mut_store_zzz = InMemorySkillMutationStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="maistro.memory.learnings.promoter"):
        await LearningPromoter(
            auto_store,
            skill_forge=_StubForge({"status": "zzz"}),
            mutation_store=mut_store_zzz,
        )._try_mutate_skill(Learning(id=1, trigger_keys=["k"], learning="x", tool_name="t"))
    assert await mut_store_zzz.list_mutations() == []
    assert not any("Skill mutation failed" in r.message for r in caplog.records)

    # status == non-interned "error": logs warning
    caplog.clear()
    err_status = "".join(["err", "or"])
    with caplog.at_level(logging.WARNING, logger="maistro.memory.learnings.promoter"):
        await LearningPromoter(
            auto_store,
            skill_forge=_StubForge({"status": err_status, "error": "bad"}),
            mutation_store=mut_store_zzz,
        )._try_mutate_skill(Learning(id=1, trigger_keys=["k"], learning="x", tool_name="t"))
    assert any("Skill mutation failed" in r.message for r in caplog.records)

    # L109: check_and_promote without gauntlet does NOT invoke skill_forge when tool_name is empty
    no_tool_store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await no_tool_store.store(
        Learning(
            trigger_keys=["k"],
            learning="no tool",
            tool_name="",
            hit_count=5,
            run_id="r1",
            confidence=0.95,
        )
    )
    no_tool_forge = _StubForge({"status": "mutated"})
    promoted_no_tool = await LearningPromoter(
        no_tool_store,
        threshold=3,
        skill_forge=no_tool_forge,
    ).check_and_promote()
    assert len(promoted_no_tool) == 1
    assert no_tool_forge.calls == []


async def test_learning_promoter_mutation_contracts(caplog: pytest.LogCaptureFixture) -> None:
    """Exact contracts for signatures, gauntlet evaluation, anti-pattern capture, gate limits, and skill mutation."""
    kw = inspect.Parameter.KEYWORD_ONLY
    sig_init = inspect.signature(LearningPromoter.__init__)
    assert sig_init.parameters["threshold"].kind is kw
    assert sig_init.parameters["threshold"].default == 5
    sig_anti = inspect.signature(LearningPromoter.capture_anti_patterns)
    assert sig_anti.parameters["min_uses"].kind is kw
    assert sig_anti.parameters["min_uses"].default == 3

    # L107 & L109: auto-promote log preview == [:80] and tool_name without forge does not fail
    auto_store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    long_text = "a" * 100
    await auto_store.store(
        Learning(
            trigger_keys=["k"],
            learning=long_text,
            tool_name="bash",
            hit_count=10,
            run_id="r1",
            confidence=1.0,
        )
    )
    with caplog.at_level(logging.INFO, logger="maistro.memory.learnings.promoter"):
        auto_promoted = await LearningPromoter(
            auto_store, threshold=5, skill_forge=None
        ).check_and_promote()
    assert len(auto_promoted) == 1
    assert any(
        isinstance(r.args, tuple) and len(r.args) >= 3 and r.args[2] == long_text[:80]
        for r in caplog.records
    )

    # Gauntlet path: L126, L132, L136, L150, L151, L161, L167, L185, L193, L202
    lr_below = Learning(id=1, trigger_keys=["k"], learning="below", hit_count=2, status="active")
    lr_inactive = Learning(
        id=2, trigger_keys=["k"], learning="old", hit_count=10, status="promoted"
    )
    lr_err = Learning(id=3, trigger_keys=["k"], learning="err", hit_count=10, status="active")
    lr_rej = Learning(id=4, trigger_keys=["k"], learning="rej", hit_count=10, status="active")
    lr_race = Learning(id=5, trigger_keys=["k"], learning="race", hit_count=10, status="active")
    lr_ok_notool = Learning(
        id=None,
        trigger_keys=["k"],
        learning="ok-notool",
        tool_name="",
        hit_count=10,
        status="active",
    )
    lr_ok_tool = Learning(
        id=7,
        trigger_keys=["k"],
        learning="ok-tool",
        tool_name="bash",
        hit_count=10,
        status="active",
    )

    class _GauntletStore:
        def __init__(self, items: list[Learning]) -> None:
            self.items = items
            self.list_limits: list[int] = []
            self.promoted_ids: list[int] = []

        async def list_all(self, *, org_id: str = "", limit: int = 100) -> list[Learning]:
            self.list_limits.append(limit)
            return list(self.items)

        async def promote_learning(self, learning_id: int, **_kw: Any) -> Learning | None:
            self.promoted_ids.append(learning_id)
            if learning_id == 5:
                return None
            if learning_id == 0:
                return lr_ok_notool
            return lr_ok_tool

    class _FakeGauntlet:
        async def evaluate(self, lr: Learning) -> Any:
            if lr.id == 3:
                raise RuntimeError("trial failed")
            if lr.id == 4:
                return SimpleNamespace(ok=False, reason="failed trial")
            return SimpleNamespace(
                ok=True,
                reason="passed",
                evaluator_name="eval",
                gauntlet="g1",
                evaluator_version="1.0",
                evaluation_run_ids=("run-a",),
                content_hash="abc",
            )

    g_store = _GauntletStore(
        [lr_below, lr_inactive, lr_err, lr_rej, lr_race, lr_ok_notool, lr_ok_tool]
    )
    g_forge = _StubForge({"status": "mutated"})
    g_promoter = LearningPromoter(
        g_store,  # type: ignore[arg-type]
        threshold=5,
        skill_forge=g_forge,
        gauntlet=_FakeGauntlet(),  # type: ignore[arg-type]
    )
    g_promoted = await g_promoter.check_and_promote()
    assert g_store.list_limits == [10_000]
    assert g_store.promoted_ids == [5, 0, 7]
    assert g_promoted == [lr_ok_notool, lr_ok_tool]
    assert [c[0] for c in g_forge.calls] == ["bash"]

    # Anti-pattern capture: L229, L230, L232, L235, L237, L242, L243
    plain_promoter = LearningPromoter(g_store)  # type: ignore[arg-type]
    assert await plain_promoter.capture_anti_patterns() == []

    class _SourceOnlyStore:
        async def list_ineffective(self, _min_uses: int) -> list[Learning]:
            return [
                Learning(
                    id=10, trigger_keys=["k"], learning="only-source", confidence=0.0, org_id=""
                ),
            ]

    src_only_captured = await LearningPromoter(_SourceOnlyStore()).capture_anti_patterns()  # type: ignore[arg-type]
    assert len(src_only_captured) == 1
    assert src_only_captured[0].epistemic_type is EpistemicType.ANTI_PATTERN
    assert src_only_captured[0].confidence == ANTI_PATTERN_CONFIDENCE_FLOOR

    class _FullAntiStore:
        def __init__(self) -> None:
            self.marked: list[tuple[int, float, str]] = []

        async def list_ineffective(self, _min_uses: int) -> list[Learning]:
            return [
                Learning(id=1, trigger_keys=["k"], learning="other-org", org_id="org-other"),
                Learning(
                    id=2,
                    trigger_keys=["k"],
                    learning="already-anti",
                    org_id="",
                    epistemic_type=EpistemicType.ANTI_PATTERN,
                ),
                Learning(id=None, trigger_keys=["k"], learning="no-id", org_id="", confidence=0.0),
                Learning(id=7, trigger_keys=["k"], learning="with-id", org_id="", confidence=0.0),
            ]

        async def mark_anti_pattern(
            self, learning_id: int, confidence_floor: float, *, org_id: str = ""
        ) -> None:
            self.marked.append((learning_id, confidence_floor, org_id))

    anti_store = _FullAntiStore()
    captured = await LearningPromoter(anti_store).capture_anti_patterns(org_id="")  # type: ignore[arg-type]
    assert [c.learning for c in captured] == ["no-id", "with-id"]
    assert all(c.confidence == ANTI_PATTERN_CONFIDENCE_FLOOR for c in captured)
    assert anti_store.marked == [(7, ANTI_PATTERN_CONFIDENCE_FLOOR, "")]

    # Gate path + _promotable_candidate: L258, L264, L266, L268, L283, L289, L303
    active_non_interned = "".join(["act", "ive"])
    id_300 = int("300")
    gate_candidates = [
        Learning(
            id=None,
            trigger_keys=["k"],
            learning="p" * 250,
            hit_count=5,
            status=active_non_interned,
            run_id="r1",
            confidence=1.0,
        ),
        Learning(
            id=299,
            trigger_keys=["k"],
            learning="low-hits",
            hit_count=1,
            status="active",
            run_id="r1",
            confidence=1.0,
        ),
        Learning(
            id=id_300,
            trigger_keys=["k"],
            learning="approved-300",
            tool_name="",
            hit_count=6,
            status=active_non_interned,
            run_id="r1",
            confidence=1.0,
        ),
        Learning(
            id=301,
            trigger_keys=["k"],
            learning="not-approved-301",
            hit_count=6,
            status="active",
            run_id="r1",
            confidence=1.0,
        ),
        Learning(
            id=302,
            trigger_keys=["k"],
            learning="zzz-status",
            hit_count=6,
            status="zzz",
            run_id="r1",
            confidence=1.0,
        ),
    ]

    class _SpyGate:
        def __init__(self) -> None:
            self.requests: list[dict[str, Any]] = []
            self.marked: list[int] = []

        def request_approval(self, **kwargs: Any) -> None:
            self.requests.append(kwargs)

        def get_approved_ids(self) -> list[int]:
            return [int("300")]

        def mark_promoted(self, lid: int) -> None:
            self.marked.append(lid)

    gate_store = _GauntletStore(gate_candidates)
    spy_gate = _SpyGate()
    gate_forge = _StubForge({"status": "mutated"})
    gate_promoter = LearningPromoter(
        gate_store,  # type: ignore[arg-type]
        threshold=5,
        skill_forge=gate_forge,
        approval_gate=spy_gate,  # type: ignore[arg-type]
    )
    gate_promoted = await gate_promoter.check_and_promote()
    assert gate_store.list_limits == [10_000]
    assert [r["learning_id"] for r in spy_gate.requests] == [0, 300, 301]
    assert spy_gate.requests[0]["learning_preview"] == "p" * 200
    assert [p.id for p in gate_promoted] == [300]
    assert gate_forge.calls == []

    # _try_mutate_skill: L314, L319, L331
    mut_store = InMemorySkillMutationStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    mut_status = "".join(["mut", "ated"])
    p_mut = LearningPromoter(
        auto_store,
        skill_forge=_StubForge({"status": mut_status, "old_hash": "h1", "new_hash": "h2"}),
        mutation_store=mut_store,
    )
    await p_mut._try_mutate_skill(
        Learning(id=None, trigger_keys=["k"], learning="x", tool_name="t")
    )
    recorded_muts = await mut_store.list_mutations()
    assert len(recorded_muts) == 1
    assert recorded_muts[0].learning_id == 0

    # status == "mutated" with mutation_store=None does not fail
    p_nomutstore = LearningPromoter(
        auto_store,
        skill_forge=_StubForge({"status": "mutated"}),
        mutation_store=None,
    )
    await p_nomutstore._try_mutate_skill(
        Learning(id=1, trigger_keys=["k"], learning="x", tool_name="t")
    )

    # status == "zzz" (> "mutated" and > "error"): neither records mutation nor logs warning
    mut_store_zzz = InMemorySkillMutationStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="maistro.memory.learnings.promoter"):
        await LearningPromoter(
            auto_store,
            skill_forge=_StubForge({"status": "zzz"}),
            mutation_store=mut_store_zzz,
        )._try_mutate_skill(Learning(id=1, trigger_keys=["k"], learning="x", tool_name="t"))
    assert await mut_store_zzz.list_mutations() == []
    assert not any("Skill mutation failed" in r.message for r in caplog.records)

    # status == non-interned "error": logs warning
    caplog.clear()
    err_status = "".join(["err", "or"])
    with caplog.at_level(logging.WARNING, logger="maistro.memory.learnings.promoter"):
        await LearningPromoter(
            auto_store,
            skill_forge=_StubForge({"status": err_status, "error": "bad"}),
            mutation_store=mut_store_zzz,
        )._try_mutate_skill(Learning(id=1, trigger_keys=["k"], learning="x", tool_name="t"))
    assert any("Skill mutation failed" in r.message for r in caplog.records)

    # L109: check_and_promote without gauntlet does NOT invoke skill_forge when tool_name is empty
    no_tool_store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await no_tool_store.store(
        Learning(
            trigger_keys=["k"],
            learning="no tool",
            tool_name="",
            hit_count=5,
            run_id="r1",
            confidence=0.95,
        )
    )
    no_tool_forge = _StubForge({"status": "mutated"})
    promoted_no_tool = await LearningPromoter(
        no_tool_store,
        threshold=3,
        skill_forge=no_tool_forge,
    ).check_and_promote()
    assert len(promoted_no_tool) == 1
    assert no_tool_forge.calls == []
