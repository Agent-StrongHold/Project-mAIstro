"""Embedding-based hybrid search for learnings.

Combines keyword matching (fast, zero-cost) with cosine similarity
on embedding vectors (semantic, requires embedding client).

Graceful fallback: if no embedding client is configured or it fails,
reverts to keyword-only search. Same API as InMemoryLearningStore.

Ported from Stronghold.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from typing import TYPE_CHECKING

from maistro.memory.exposure import Actor
from maistro.memory.learnings.evidence import DEFAULT_MIN_PROMOTION_CONFIDENCE
from maistro.types.memory import CONTRADICT_DELTA, REINFORCE_DELTA

if TYPE_CHECKING:
    from datetime import datetime

    from maistro.memory.learnings.store import InMemoryLearningStore
    from maistro.protocols.embeddings import EmbeddingClient
    from maistro.types.memory import Learning

logger = logging.getLogger(__name__)

KEYWORD_WEIGHT = 1.0
EMBEDDING_WEIGHT = 3.0
MIN_COMBINED_SCORE = 0.3


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors.

    Returns 0.0 for zero-length or mismatched vectors.
    """
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class NoopEmbeddingClient:
    """Returns zero vectors. For testing when no embedding model is available."""

    def __init__(self, dimension: int = 384) -> None:
        self._dimension = dimension

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed(self, text: str) -> list[float]:
        return [0.0] * self._dimension

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * self._dimension for _ in texts]


class FakeEmbeddingClient:
    """Returns deterministic vectors based on text hash. For testing hybrid search.

    Uses hashlib.sha256 so the output is stable across processes (not a
    cryptographic use — only a reproducible stand-in for an embedding API).
    """

    def __init__(self, dimension: int = 8) -> None:
        self._dimension = dimension

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed(self, text: str) -> list[float]:
        import hashlib

        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return [
            float(((digest[i % len(digest)] >> (i % 8)) & 1) + 0.001)
            for i in range(self._dimension)
        ]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed(t) for t in texts]


class HybridLearningStore:
    """Wraps InMemoryLearningStore with embedding-based hybrid search.

    Delegates all writes to the underlying store. Enhances find_relevant()
    with cosine similarity scoring when an embedding client is available.
    """

    def __init__(
        self,
        store: InMemoryLearningStore,
        embedding_client: EmbeddingClient | None = None,
    ) -> None:
        self._store = store
        self._embeddings = embedding_client
        self._embedding_cache: dict[int, list[float]] = {}

    async def store(self, learning: Learning) -> int:
        """Store a learning and compute its embedding."""
        learning_id = await self._store.store(learning)
        if self._embeddings and learning.learning:
            try:
                vec = await self._embeddings.embed(learning.learning)
                self._embedding_cache[learning_id] = vec
            except Exception:
                logger.warning("Embedding failed for learning #%s, keyword-only", learning_id)
        return learning_id

    async def find_relevant(
        self,
        user_text: str,
        *,
        agent_id: str | None = None,
        user_id: str | None = None,
        team_id: str | None = None,
        org_id: str = "",
        max_results: int = 10,
    ) -> list[Learning]:
        """Hybrid search: keyword score + embedding cosine similarity.

        Combined score = keyword_score * KEYWORD_WEIGHT + cosine_sim * EMBEDDING_WEIGHT
        Falls back to keyword-only if embedding client unavailable.

        ``org_id`` is forwarded to the underlying store so org-scoped isolation
        (required by the LearningStore protocol) is preserved through hybrid search.
        """
        keyword_results = await self._store.find_relevant(
            user_text,
            agent_id=agent_id,
            user_id=user_id,
            team_id=team_id,
            org_id=org_id,
            max_results=max_results * 2,
        )

        if not self._embeddings or not keyword_results:
            return keyword_results[:max_results]

        try:
            query_vec = await self._embeddings.embed(user_text)
        except Exception:
            logger.debug("Query embedding failed, falling back to keyword-only")
            return keyword_results[:max_results]

        if all(v == 0.0 for v in query_vec):
            return keyword_results[:max_results]

        scored: list[tuple[float, Learning]] = []
        for i, learning in enumerate(keyword_results):
            kw_score = (len(keyword_results) - i) / len(keyword_results)

            embed_score = 0.0
            if learning.id is not None and learning.id in self._embedding_cache:
                embed_score = cosine_similarity(query_vec, self._embedding_cache[learning.id])
            elif learning.learning and self._embeddings:
                try:
                    vec = await self._embeddings.embed(learning.learning)
                    embed_score = cosine_similarity(query_vec, vec)
                    if learning.id is not None:
                        self._embedding_cache[learning.id] = vec
                except Exception as _exc:
                    __import__("logging").getLogger("maistro.memory.learnings.embeddings").warning(
                        "error_swallowed file=%s line=%d: %s",
                        "packages/maistro-core/src/maistro/memory/learnings/embeddings.py",
                        158,
                        _exc,
                    )
                    pass

            combined = kw_score * KEYWORD_WEIGHT + embed_score * EMBEDDING_WEIGHT
            if combined >= MIN_COMBINED_SCORE:
                scored.append((combined, learning))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [lr for _, lr in scored[:max_results]]

    async def mark_used(self, learning_ids: list[int]) -> None:
        await self._store.mark_used(learning_ids)

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[Learning]:
        """Delegate: provenance is the wrapped store's to answer (#709)."""
        return await self._store.produced_by(run_id, org_id=org_id)

    async def check_auto_promotions(
        self,
        threshold: int = 5,
        *,
        min_confidence: float = DEFAULT_MIN_PROMOTION_CONFIDENCE,
    ) -> list[Learning]:
        return await self._store.check_auto_promotions(threshold, min_confidence=min_confidence)

    async def promote_learning(
        self,
        learning_id: int,
        *,
        org_id: str = "",
        validated_by: str = "",
        evaluator_version: str = "",
        validated_at: datetime | None = None,
        validation_run_ids: Sequence[str] = (),
        validation_content_hash: str = "",
    ) -> Learning | None:
        """Delegate: this wrapper adds search ranking, not promotion policy (M4-B2)."""
        return await self._store.promote_learning(
            learning_id,
            org_id=org_id,
            validated_by=validated_by,
            evaluator_version=evaluator_version,
            validated_at=validated_at,
            validation_run_ids=validation_run_ids,
            validation_content_hash=validation_content_hash,
        )

    async def get_promoted(
        self,
        task_type: str | None = None,
        *,
        org_id: str = "",
        team_id: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[Learning]:
        return await self._store.get_promoted(
            task_type,
            org_id=org_id,
            team_id=team_id,
            user_id=user_id,
            agent_id=agent_id,
        )

    # M4-B lifecycle (ADR-100126-8c2d, #120): pass-throughs, spelled out for the
    # same reason the durable hybrid spells its own out — the protocol is what
    # the container type checks against, and a dynamic forward satisfies the
    # runtime while leaving mypy blind to every delegated method.

    async def get(self, learning_id: int, *, org_id: str = "") -> Learning | None:
        return await self._store.get(learning_id, org_id=org_id)

    async def reinforce(
        self, learning_id: int, delta: float = REINFORCE_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        return await self._store.reinforce(learning_id, delta, org_id=org_id)

    async def contradict(
        self, learning_id: int, delta: float = CONTRADICT_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        return await self._store.contradict(learning_id, delta, org_id=org_id)

    async def supersede(
        self,
        old_id: int,
        replacement: Learning,
        *,
        org_id: str = "",
        actor: Actor = Actor.AGENT,
    ) -> int:
        return await self._store.supersede(old_id, replacement, org_id=org_id, actor=actor)

    async def apply_decay(
        self,
        *,
        now: datetime | None = None,
        half_life_days: float | None = None,
    ) -> int:
        return await self._store.apply_decay(now=now, half_life_days=half_life_days)

    async def consolidate(
        self,
        *,
        org_id: str = "",
        tool_name: str | None = None,
        actor: Actor = Actor.AGENT,
    ) -> list[Learning]:
        return await self._store.consolidate(org_id=org_id, tool_name=tool_name, actor=actor)
