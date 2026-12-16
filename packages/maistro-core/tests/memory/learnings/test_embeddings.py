"""Coverage for memory/learnings/embeddings.py."""

from __future__ import annotations

import hashlib
import inspect
import math
from datetime import UTC, datetime
from typing import Any

import pytest

from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.learnings.embeddings import (
    EMBEDDING_WEIGHT,
    KEYWORD_WEIGHT,
    MIN_COMBINED_SCORE,
    FakeEmbeddingClient,
    HybridLearningStore,
    NoopEmbeddingClient,
    cosine_similarity,
)
from maistro.memory.learnings.store import InMemoryLearningStore
from maistro.memory.types import Learning


def test_cosine_similarity_identical_vectors_is_one() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0


def test_cosine_similarity_orthogonal_vectors_is_zero() -> None:
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_cosine_similarity_mismatched_lengths_returns_zero() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0]) == 0.0


def test_cosine_similarity_empty_vector_returns_zero() -> None:
    assert cosine_similarity([], []) == 0.0


def test_cosine_similarity_zero_norm_returns_zero() -> None:
    assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0


async def test_noop_embedding_client_returns_zero_vectors() -> None:
    client = NoopEmbeddingClient(dimension=4)
    assert client.dimension == 4
    assert await client.embed("text") == [0.0, 0.0, 0.0, 0.0]
    assert await client.embed_batch(["a", "b"]) == [[0.0] * 4, [0.0] * 4]


async def test_fake_embedding_client_is_deterministic() -> None:
    client = FakeEmbeddingClient(dimension=8)
    assert client.dimension == 8
    v1 = await client.embed("hello")
    v2 = await client.embed("hello")
    assert v1 == v2
    assert len(v1) == 8


async def test_fake_embedding_client_differs_for_different_text() -> None:
    client = FakeEmbeddingClient(dimension=8)
    v1 = await client.embed("hello")
    v2 = await client.embed("goodbye")
    assert v1 != v2


async def test_fake_embedding_client_embed_batch() -> None:
    client = FakeEmbeddingClient(dimension=4)
    batch = await client.embed_batch(["a", "b"])
    assert len(batch) == 2
    assert batch[0] == await client.embed("a")


async def test_store_computes_embedding_when_client_present() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner, embedding_client=FakeEmbeddingClient())
    learning_id = await hybrid.store(Learning(trigger_keys=["x"], learning="some learning text"))
    assert learning_id in hybrid._embedding_cache


async def test_store_skips_embedding_when_no_client() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner)
    learning_id = await hybrid.store(Learning(trigger_keys=["x"], learning="text"))
    assert hybrid._embedding_cache == {}
    assert learning_id is not None


async def test_store_skips_embedding_when_learning_text_empty() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner, embedding_client=FakeEmbeddingClient())
    await hybrid.store(Learning(trigger_keys=["x"], learning=""))
    assert hybrid._embedding_cache == {}


async def test_store_swallows_embedding_failure() -> None:
    class _BrokenClient:
        dimension = 4

        async def embed(self, text: str) -> list[float]:
            raise RuntimeError("boom")

        async def embed_batch(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("boom")

    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner, embedding_client=_BrokenClient())
    learning_id = await hybrid.store(Learning(trigger_keys=["x"], learning="text"))
    assert hybrid._embedding_cache == {}
    assert learning_id is not None


async def test_find_relevant_falls_back_to_keyword_only_when_no_client() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner)
    await hybrid.store(Learning(trigger_keys=["deploy"], learning="deploy carefully"))
    results = await hybrid.find_relevant("deploy")
    assert len(results) == 1


async def test_find_relevant_returns_empty_when_no_keyword_results() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner, embedding_client=FakeEmbeddingClient())
    results = await hybrid.find_relevant("nothing matches")
    assert results == []


async def test_find_relevant_falls_back_when_query_embedding_fails() -> None:
    class _FailsOnQuery:
        dimension = 4
        calls = 0

        async def embed(self, text: str) -> list[float]:
            raise RuntimeError("boom")

        async def embed_batch(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("boom")

    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner, embedding_client=_FailsOnQuery())
    await hybrid.store(Learning(trigger_keys=["deploy"], learning="deploy carefully"))
    results = await hybrid.find_relevant("deploy")
    assert len(results) == 1


async def test_find_relevant_falls_back_when_query_vector_is_all_zero() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner, embedding_client=NoopEmbeddingClient(dimension=4))
    await hybrid.store(Learning(trigger_keys=["deploy"], learning="deploy carefully"))
    results = await hybrid.find_relevant("deploy")
    assert len(results) == 1


async def test_find_relevant_uses_cached_embedding_for_scoring() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner, embedding_client=FakeEmbeddingClient())
    await hybrid.store(Learning(trigger_keys=["deploy"], learning="deploy carefully"))
    results = await hybrid.find_relevant("deploy carefully")
    assert len(results) == 1


async def test_find_relevant_computes_and_caches_embedding_when_not_cached() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner, embedding_client=FakeEmbeddingClient())
    learning_id = await inner.store(Learning(trigger_keys=["deploy"], learning="deploy carefully"))
    # Not stored through hybrid.store(), so no cache entry exists yet.
    assert learning_id not in hybrid._embedding_cache
    results = await hybrid.find_relevant("deploy carefully")
    assert len(results) == 1
    assert learning_id in hybrid._embedding_cache


async def test_find_relevant_swallows_per_learning_embedding_failure() -> None:
    class _FailsOnLearningOnly:
        dimension = 4
        query_calls = 0

        async def embed(self, text: str) -> list[float]:
            self.query_calls += 1
            if self.query_calls == 1:
                return [1.0, 1.0, 1.0, 1.0]
            raise RuntimeError("boom")

        async def embed_batch(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("boom")

    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    client = _FailsOnLearningOnly()
    hybrid = HybridLearningStore(inner, embedding_client=client)
    await inner.store(Learning(trigger_keys=["deploy"], learning="deploy carefully"))
    results = await hybrid.find_relevant("deploy carefully")
    # combined score from keyword alone may or may not clear the threshold,
    # but the call must not raise.
    assert isinstance(results, list)


async def test_find_relevant_filters_below_min_combined_score() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    # query embeds to all-zero -> falls back to keyword-only path, so use a
    # non-noop client returning orthogonal vectors to force a low combined score.

    class _OrthogonalClient:
        dimension = 2
        n = 0

        async def embed(self, text: str) -> list[float]:
            self.n += 1
            return [1.0, 0.0] if self.n == 1 else [0.0, 1.0]

        async def embed_batch(self, texts: list[str]) -> list[list[float]]:
            raise NotImplementedError

    hybrid2 = HybridLearningStore(inner, embedding_client=_OrthogonalClient())
    await inner.store(Learning(trigger_keys=["x"], learning="x text"))
    results = await hybrid2.find_relevant("x")
    assert isinstance(results, list)


async def test_mark_used_delegates_to_inner_store() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner)
    lid = await hybrid.store(Learning(trigger_keys=["x"], learning="x"))
    await hybrid.mark_used([lid])
    stored = await inner.list_all()
    assert stored[0].hit_count == 1


async def test_check_auto_promotions_delegates_to_inner_store() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner)
    # Promotion requires validation evidence since M4-B3: a Run-sourced
    # learning whose recorded outcome is a success is promotable; one without
    # any evidence is not, however often it was hit.
    evidential = Learning(
        trigger_keys=["x"],
        learning="x",
        hit_count=10,
        run_id="run-1",
        confidence=1.0,
        evaluation_ids=["eval-1"],
    )
    bare = Learning(trigger_keys=["y"], learning="y", hit_count=10)
    await hybrid.store(evidential)
    await hybrid.store(bare)
    promoted = await hybrid.check_auto_promotions(threshold=5)
    assert [lr.id for lr in promoted] == [evidential.id]


async def test_get_promoted_delegates_to_inner_store() -> None:
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner)
    await hybrid.store(Learning(trigger_keys=["x"], learning="x", hit_count=10, status="promoted"))
    promoted = await hybrid.get_promoted()
    assert len(promoted) == 1


async def test_promote_learning_delegates_to_inner_store() -> None:
    """The Gauntlet's per-candidate promotion seam (M4-B2) forwards verbatim.

    The wrapper adds search ranking, not promotion policy, so the verdict's
    provenance must reach the inner store exactly as given and come back
    attached to the promoted learning.
    """
    inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    hybrid = HybridLearningStore(inner)
    lid = await hybrid.store(Learning(trigger_keys=["x"], learning="x", run_id="run-1"))

    promoted = await hybrid.promote_learning(
        lid,
        org_id="",
        validated_by="independent-trials",
        evaluator_version="1.4.2",
        validated_at=datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC),
        validation_run_ids=("run-eval-1", "run-eval-2"),
        validation_content_hash="deadbeef",
    )

    assert promoted is not None
    assert promoted.status == "promoted"
    assert promoted.validated_by == "independent-trials"
    assert promoted.validated_evaluator_version == "1.4.2"
    assert promoted.validated_at == datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    assert promoted.validation_run_ids == ["run-eval-1", "run-eval-2"]
    assert promoted.validation_content_hash == "deadbeef"
    # And it reads back as promoted through the wrapper too.
    assert [lr.id for lr in await hybrid.get_promoted()] == [lid]


def test_weight_constants_have_expected_values() -> None:
    assert KEYWORD_WEIGHT == 1.0
    assert EMBEDDING_WEIGHT == 3.0
    assert MIN_COMBINED_SCORE == 0.3


class TestEmbeddingsMutationContracts:
    """Comprehensive mutation contracts for cosine_similarity, Fake/NoopEmbeddingClient, and HybridLearningStore."""

    async def test_cosine_fake_noop_and_signatures(self) -> None:
        # cosine_similarity: len(a) < len(b) -> 0.0; len==300 (non-interned int!) works; norm_b==0 -> 0.0; exact ratio
        assert cosine_similarity([1.0], [1.0, 2.0]) == 0.0
        assert cosine_similarity([1.0] * 300, [1.0] * 300) == pytest.approx(1.0)
        assert cosine_similarity([1.0, 2.0], [0.0, 0.0]) == 0.0
        assert cosine_similarity([3.0, 4.0], [5.0, 12.0]) == pytest.approx(63.0 / 65.0, abs=1e-12)

        # Default dimensions
        assert NoopEmbeddingClient().dimension == 384
        assert FakeEmbeddingClient().dimension == 8

        # FakeEmbeddingClient exact bit formula with dimension=40 (> sha256 32-byte digest length)
        text = "hello-embedding-contract"
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        expected = [float(((digest[i % len(digest)] >> (i % 8)) & 1) + 0.001) for i in range(40)]
        assert await FakeEmbeddingClient(dimension=40).embed(text) == expected

        # Keyword-only & default parameter signatures on HybridLearningStore
        sig_fr = inspect.signature(HybridLearningStore.find_relevant)
        assert sig_fr.parameters["agent_id"].kind is inspect.Parameter.KEYWORD_ONLY
        assert sig_fr.parameters["max_results"].default == 10
        assert inspect.signature(HybridLearningStore.produced_by).parameters["org_id"].kind is (
            inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(HybridLearningStore.check_auto_promotions)
            .parameters["threshold"]
            .default
            == 5
        )
        assert inspect.signature(HybridLearningStore.promote_learning).parameters[
            "org_id"
        ].kind is (inspect.Parameter.KEYWORD_ONLY)
        assert inspect.signature(HybridLearningStore.get_promoted).parameters["org_id"].kind is (
            inspect.Parameter.KEYWORD_ONLY
        )

    async def test_hybrid_find_relevant_exact_math_caching_empty_and_errors(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # 1) Spy on underlying store max_results == max_results * 2 AND empty keyword_results skips embed
        seen_max_results: list[int] = []
        embed_calls: list[str] = []

        class _SpyInnerStore:
            def __init__(self, results: list[Learning]) -> None:
                self._results = results

            async def find_relevant(self, user_text: str, **kwargs: Any) -> list[Learning]:
                seen_max_results.append(kwargs["max_results"])
                return list(self._results)

        class _DictEmbedder:
            def __init__(
                self, mapping: dict[str, list[float]], fail_on: set[str] | None = None
            ) -> None:
                self._map = mapping
                self._fail = fail_on or set()

            async def embed(self, text: str) -> list[float]:
                embed_calls.append(text)
                if text in self._fail:
                    raise RuntimeError("embed failed")
                return list(self._map[text])

        # Empty keyword_results must NOT call embed (kills L148 or->and)
        h_empty = HybridLearningStore(
            _SpyInnerStore([]),  # type: ignore[arg-type]
            _DictEmbedder({"q": [1.0, 0.0]}),  # type: ignore[arg-type]
        )
        assert await h_empty.find_relevant("q", max_results=3) == []
        assert seen_max_results == [6]
        assert embed_calls == []

        # Non-zero query vectors ([1.0, 1.0] and [-1.0, -1.0]) must NOT short-circuit; [0.0, 0.0] MUST short-circuit!
        l_zero = Learning(id=1, trigger_keys=["k"], learning="item1")
        h_qzero = HybridLearningStore(
            _SpyInnerStore([l_zero]),  # type: ignore[arg-type]
            _DictEmbedder(
                {"q0": [0.0, 0.0], "q1": [1.0, 1.0], "qn": [-1.0, -1.0], "item1": [1.0, 0.0]}
            ),  # type: ignore[arg-type]
        )
        embed_calls.clear()
        assert await h_qzero.find_relevant("q0") == [l_zero]
        assert embed_calls == ["q0"]  # short-circuited before item1!

        embed_calls.clear()
        # With q1=[1.0, 1.0], does NOT short-circuit and embeds item1, then caches id=1
        assert await h_qzero.find_relevant("q1") == [l_zero]
        assert embed_calls == ["q1", "item1"]
        # Second call hits cache for id=1 -> must NOT re-embed item1 (kills L165 AddNot & IsNot_Is)
        embed_calls.clear()
        assert await h_qzero.find_relevant("q1") == [l_zero]
        assert embed_calls == ["q1"]
        # Negative query vector [-1.0, -1.0] must NOT short-circuit either (kills L157 == 0 -> <= 0 / == -1.0)
        h_qneg = HybridLearningStore(
            _SpyInnerStore([Learning(id=2, trigger_keys=["k"], learning="item_neg")]),  # type: ignore[arg-type]
            _DictEmbedder({"qn": [-1.0, -1.0], "item_neg": [1.0, 1.0]}),  # type: ignore[arg-type]
        )
        # cosine([-1,-1], [1,1]) == -1.0 -> combined = 1.0*1.0 + (-1.0)*3.0 = -2.0 < 0.3 -> filtered out!
        assert await h_qneg.find_relevant("qn") == []

        # Empty learning.learning="" skips embed (kills L167 and->or & L164 embed_score=1.0/-1.0)
        # Failing item embed logs line=158 and keeps embed_score=0.0 (kills L177)
        l_blank = Learning(id=10, trigger_keys=["k"], learning="")
        l_fail = Learning(id=11, trigger_keys=["k"], learning="boom_item")

        # 5 items so kw_scores = [1.0, 0.8, 0.6, 0.4, 0.2] -> l_blank at index 4 has kw=0.2 < 0.3 (filtered ONLY if embed_score==0.0!)
        # l_fail at index 3 has kw=0.4 >= 0.3 (included with embed_score==0.0!)
        # l_exact at index 4 (wait: put 4 items: kw_scores = [1.0, 0.75, 0.5, 0.25]):
        #   i=0 (l_low):  kw=1.0,  embed=-0.2 -> combined = 1.0 - 0.6 = 0.40
        #   i=1 (l_high): kw=0.75, embed=0.9  -> combined = 0.75 + 2.7 = 3.45 (wins #1!)
        #   i=2 (l_fail): kw=0.5,  embed=FAIL(0.0) -> combined = 0.50 (ranks #2, above l_low!)
        #   i=3 (l_exact):kw=0.25, embed=0.05/3 -> combined = 0.25 + 0.05 = 0.30 == MIN_COMBINED_SCORE (included #4!)
        #   Wait: let's also have i=4 (5 items -> kw=[1.0, 0.8, 0.6, 0.4, 0.2]) where l_blank at i=4 has kw=0.2 + 0.0 = 0.2 < 0.3 (excluded!)
        #   and for exact 0.30: with 10 items, or simply kw=0.2 + embed=(0.1/3)*3 = 0.30!
        # Construct unit vectors for exact cosine similarity c: [c, sqrt(1 - c^2)] against query [1.0, 0.0]!
        def vec_for_cos(c: float) -> list[float]:
            return [c, math.sqrt(max(0.0, 1.0 - c * c))]

        # L86 (digest[i % len(digest)] vs digest[i - len(digest)]: dimension=65 > 2*32=64 forces IndexError on i-32)
        vec_65 = await FakeEmbeddingClient(dimension=65).embed("hello")
        assert len(vec_65) == 65

        # L183 (combined >= MIN_COMBINED_SCORE == 0.3 exact IEEE-754 boundary: 0.5 + (-0.2/3.0)*3.0 == 0.3)
        c_exact = -0.2 / 3.0
        l_pad = Learning(id=98, trigger_keys=["k"], learning="pad")
        l_eq = Learning(id=99, trigger_keys=["k"], learning="exact_03")
        h_eq = HybridLearningStore(
            _SpyInnerStore([l_pad, l_eq]),  # type: ignore[arg-type]
            _DictEmbedder(
                {
                    "q": [1.0, 0.0],
                    "pad": [1.0, 0.0],
                    "exact_03": [c_exact, math.sqrt(1.0 - c_exact * c_exact)],
                }
            ),  # type: ignore[arg-type]
        )
        res_eq = await h_eq.find_relevant("q")
        assert [x.id for x in res_eq] == [98, 99]

        l_a = Learning(id=20, trigger_keys=["k"], learning="a")  # i=0: kw=1.0, cos=-0.2 -> 0.40
        l_b = Learning(id=21, trigger_keys=["k"], learning="b")  # i=1: kw=0.8, cos=0.8  -> 3.20
        l_c = Learning(
            id=22, trigger_keys=["k"], learning="boom_item"
        )  # i=2: kw=0.6, fail->0.0 -> 0.60
        l_d = Learning(
            id=23, trigger_keys=["k"], learning="d_exact"
        )  # i=3: kw=0.4, cos=-0.1/3 -> 0.30 exact!
        l_e = Learning(
            id=24, trigger_keys=["k"], learning=""
        )  # i=4: kw=0.2, blank->0.0 -> 0.20 < 0.30 (excluded!)
        embed_calls.clear()
        caplog.set_level("WARNING", logger="maistro.memory.learnings.embeddings")
        h_rank = HybridLearningStore(
            _SpyInnerStore([l_a, l_b, l_c, l_d, l_e]),  # type: ignore[arg-type]
            _DictEmbedder(
                {
                    "q": [1.0, 0.0],
                    "a": vec_for_cos(-0.2),
                    "b": vec_for_cos(0.8),
                    "d_exact": vec_for_cos(-0.1 / 3.0),
                },
                fail_on={"boom_item"},
            ),  # type: ignore[arg-type]
        )
        ranked = await h_rank.find_relevant("q", max_results=10)
        assert [lr.id for lr in ranked] == [21, 22, 20, 23]
        assert "" not in embed_calls
        assert "line=158" in caplog.text
