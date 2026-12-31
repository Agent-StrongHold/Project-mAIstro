"""Coverage for ScoredEpisodicRetrieval: scope filtering + hybrid lexical/vector scoring."""

from __future__ import annotations

from typing import Any, cast

import pytest

from maistro.memory.episodic.ranking import keyword_overlap
from maistro.memory.episodic.retrieval import ScoredEpisodicRetrieval
from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.scopes import MemoryAccess
from maistro.types.memory import EpisodicMemory, MemoryScope, MemoryTier

ACCESS = MemoryAccess(agent_id="agent-1", principal_id="agent-1")


def make_memory(**kwargs: object) -> EpisodicMemory:
    defaults: dict[str, object] = {
        "memory_id": "m1",
        "tier": MemoryTier.OBSERVATION,
        "content": "the cat sat on the mat",
        "weight": 0.3,
        "scope": MemoryScope.GLOBAL,
        "agent_id": "agent-1",
    }
    defaults.update(kwargs)
    return EpisodicMemory(**defaults)  # type: ignore[arg-type]


class _StubEmbeddingClient:
    """Returns a fixed vector per text, keyed by exact content match."""

    def __init__(self, vectors: dict[str, list[float]], dimension: int = 3) -> None:
        self._vectors = vectors
        self.dimension = dimension
        self.calls: list[str] = []
        self.fail_on: set[str] = set()

    async def embed(self, text: str) -> list[float]:
        self.calls.append(text)
        if text in self.fail_on:
            raise RuntimeError("embedding backend down")
        return self._vectors.get(text, [0.0, 0.0, 0.0])

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed(t) for t in texts]


class _SpyEpisodicStore:
    def __init__(self, memories: list[EpisodicMemory]) -> None:
        self._memories = memories
        self.list_calls: list[dict[str, Any]] = []

    async def list_by_scope(self, **kwargs: Any) -> list[EpisodicMemory]:
        self.list_calls.append(kwargs)
        return list(self._memories)


@pytest.fixture
def store() -> InMemoryEpisodicStore:
    return InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)


class TestScopeFilteringAndEmptyResults:
    async def test_returns_empty_list_when_no_memories_match_scope(
        self, store: InMemoryEpisodicStore
    ) -> None:
        store._memories.append(make_memory(agent_id="agent-2", user_id="u1"))
        retrieval = ScoredEpisodicRetrieval(store)
        result = await retrieval.retrieve("cat", access=ACCESS)
        assert result == []

    async def test_excludes_deleted_memories(self, store: InMemoryEpisodicStore) -> None:
        store._memories.append(make_memory(deleted=True))
        retrieval = ScoredEpisodicRetrieval(store)
        result = await retrieval.retrieve("cat", access=ACCESS)
        assert result == []

    async def test_returns_empty_when_zero_lexical_and_vector_score(
        self, store: InMemoryEpisodicStore
    ) -> None:
        store._memories.append(make_memory(content="completely unrelated text"))
        retrieval = ScoredEpisodicRetrieval(store)
        result = await retrieval.retrieve("xyz", access=ACCESS)
        assert result == []


class TestLexicalScoring:
    async def test_keyword_overlap_ranks_higher_match_first(
        self, store: InMemoryEpisodicStore
    ) -> None:
        store._memories.append(make_memory(memory_id="low", content="cat"))
        store._memories.append(make_memory(memory_id="high", content="cat sat mat"))
        retrieval = ScoredEpisodicRetrieval(store)
        result = await retrieval.retrieve("cat sat mat", access=ACCESS)
        assert [m.memory_id for m in result] == ["high", "low"]

    async def test_weight_scales_score_higher_weight_wins_tie_lexical_score(
        self, store: InMemoryEpisodicStore
    ) -> None:
        store._memories.append(make_memory(memory_id="light", content="cat", weight=0.1))
        store._memories.append(make_memory(memory_id="heavy", content="cat", weight=0.9))
        retrieval = ScoredEpisodicRetrieval(store)
        result = await retrieval.retrieve("cat", access=ACCESS)
        assert [m.memory_id for m in result] == ["heavy", "light"]

    async def test_limit_truncates_results(self, store: InMemoryEpisodicStore) -> None:
        for i in range(5):
            store._memories.append(make_memory(memory_id=f"m{i}", content="cat"))
        retrieval = ScoredEpisodicRetrieval(store)
        result = await retrieval.retrieve("cat", limit=2, access=ACCESS)
        assert len(result) == 2

    async def test_pool_factor_defaults_and_keyword_only_contract(self) -> None:
        memories = [make_memory(memory_id=f"m{i}", content="cat") for i in range(7)]
        spy = _SpyEpisodicStore(memories)
        retrieval = ScoredEpisodicRetrieval(cast(Any, spy))

        # Default limit=5, min_weight=0.0, pool factor=10 -> recall limit=50, output capped at 5
        result = await retrieval.retrieve("cat", access=ACCESS)
        assert len(result) == 5
        assert spy.list_calls[-1]["min_weight"] == 0.0
        assert spy.list_calls[-1]["limit"] == 50

        # limit=0 and limit=1 both clamp to max(limit, 1) * 10 == 10
        await retrieval.retrieve("cat", limit=0, access=ACCESS)
        assert spy.list_calls[-1]["limit"] == 10
        await retrieval.retrieve("cat", limit=1, access=ACCESS)
        assert spy.list_calls[-1]["limit"] == 10

        # Keyword-only scope/limit arguments kill *, -> /,
        with pytest.raises(TypeError):
            await cast(Any, retrieval.retrieve)("cat", "org-1")


class TestVectorScoring:
    async def test_vector_similarity_added_to_score_when_embeddings_available(
        self, store: InMemoryEpisodicStore
    ) -> None:
        store._memories.append(make_memory(memory_id="m1", content="alpha"))
        embeddings = _StubEmbeddingClient(
            {"alpha query": [1.0, 0.0, 0.0], "alpha": [1.0, 0.0, 0.0]}
        )
        retrieval = ScoredEpisodicRetrieval(store, embedding_client=embeddings)
        result = await retrieval.retrieve("alpha query", access=ACCESS)
        assert len(result) == 1
        assert "alpha query" in embeddings.calls
        assert "alpha" in embeddings.calls

    async def test_negative_component_vectors_are_treated_as_valid_embeddings(
        self, store: InMemoryEpisodicStore
    ) -> None:
        # All components <= 0.0 but not all == 0.0 -> valid vector with cosine 1.0
        # (kills all(value == 0.0 ...) -> all(value <= 0.0 ...))
        store._memories.append(make_memory(memory_id="m1", content="unrelated"))
        embeddings = _StubEmbeddingClient({"xyz": [-1.0, 0.0, 0.0], "unrelated": [-1.0, 0.0, 0.0]})
        retrieval = ScoredEpisodicRetrieval(store, embedding_client=embeddings)
        result = await retrieval.retrieve("xyz", access=ACCESS)
        assert [m.memory_id for m in result] == ["m1"]

    async def test_falls_back_to_keyword_only_when_query_embedding_is_all_zero(
        self, store: InMemoryEpisodicStore
    ) -> None:
        store._memories.append(make_memory(memory_id="m1", content="cat sat"))
        embeddings = _StubEmbeddingClient({"cat sat": [0.0, 0.0, 0.0]})
        retrieval = ScoredEpisodicRetrieval(store, embedding_client=embeddings)
        result = await retrieval.retrieve("cat sat", access=ACCESS)
        assert len(result) == 1
        assert embeddings.calls == ["cat sat"]

    async def test_falls_back_to_keyword_only_when_query_embedding_raises(
        self, store: InMemoryEpisodicStore
    ) -> None:
        store._memories.append(make_memory(memory_id="m1", content="cat sat"))
        embeddings = _StubEmbeddingClient({})
        embeddings.fail_on.add("cat sat")
        retrieval = ScoredEpisodicRetrieval(store, embedding_client=embeddings)
        result = await retrieval.retrieve("cat sat", access=ACCESS)
        assert len(result) == 1

    async def test_per_memory_vector_defaults_to_zero_when_embed_raises(
        self, store: InMemoryEpisodicStore
    ) -> None:
        store._memories.append(make_memory(memory_id="m1", content="cat sat"))
        embeddings = _StubEmbeddingClient({"cat sat query": [1.0, 0.0, 0.0]})
        embeddings.fail_on.add("cat sat")
        retrieval = ScoredEpisodicRetrieval(store, embedding_client=embeddings)
        result = await retrieval.retrieve("cat sat query", access=ACCESS)
        assert len(result) == 1


class TestKeywordSimilarityHelper:
    def test_empty_query_words_returns_zero(self) -> None:
        assert keyword_overlap("", make_memory(content="some content")) == 0.0

    def test_empty_content_returns_zero(self) -> None:
        assert keyword_overlap("cat", make_memory(content="")) == 0.0

    def test_partial_overlap_ratio(self) -> None:
        assert keyword_overlap("cat dog bird", make_memory(content="the cat ran")) == pytest.approx(
            1 / 3
        )
