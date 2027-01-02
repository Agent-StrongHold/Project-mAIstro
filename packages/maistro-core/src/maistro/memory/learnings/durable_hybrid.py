"""Hybrid search whose vectors survive a restart (#188).

`HybridLearningStore` holds embeddings in a process-local
`dict[int, list[float]]`. Everything it computes is discarded when the process
ends, so the first read after every restart re-embeds the whole working set —
paying for the model call again to rebuild state the database was already
holding the rows for. That is the gap the column closes, and this is the class
that uses it.

Wrapping rather than replacing: `PgLearningStore` owns the SQL and the scope
rules, and both are things this must not reimplement. The only behaviour added
here is "compute a vector on write, use it on read".
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

from maistro.memory.exposure import Actor
from maistro.memory.learnings.evidence import DEFAULT_MIN_PROMOTION_CONFIDENCE
from maistro.memory.vectors import require_matching_dimension
from maistro.types.memory import CONTRADICT_DELTA, REINFORCE_DELTA

if TYPE_CHECKING:
    from datetime import datetime

    from maistro.memory.learnings.lifecycle import StageTransition
    from maistro.persistence.pg_learnings import PgLearningStore
    from maistro.protocols.embeddings import EmbeddingClient
    from maistro.types.memory import Learning, LearningStage

logger = logging.getLogger("maistro.memory.learnings.durable_hybrid")


class DurableHybridLearningStore:
    """`PgLearningStore` plus embeddings written to, and read from, the row."""

    def __init__(self, store: PgLearningStore, embeddings: EmbeddingClient) -> None:
        """Wire a store to an embedding client of the schema's width.

        The width is checked here, at wiring time, rather than at the first
        write: a mismatch is a configuration error, and discovering it inside a
        background write path puts the message a long way from its cause.
        """
        require_matching_dimension(embeddings)
        self._store = store
        self._embeddings = embeddings

    async def store(self, learning: Learning) -> int:
        """Store a learning and persist an embedding of the row that resulted.

        The vector is computed from the **persisted** text, not from the text
        that was handed in. `PgLearningStore.store` deduplicates: a learning
        that overlaps an existing row's trigger keys increments that row's hit
        count and returns its id, leaving the existing text in place. Embedding
        the incoming text would then stamp the surviving row with a vector
        describing content it does not contain, so every later ranking would be
        about text no caller can see.

        An embedding failure is logged and swallowed. The row is already
        committed by then, and losing it because the vector could not be
        computed would trade degraded search for no memory at all -- it stays
        keyword-searchable, and `find_similar` skips it because its embedding
        is NULL.
        """
        learning_id = await self._store.store(learning)
        try:
            persisted = await self._store.text_of(learning_id)
            if persisted:
                vector = await self._embeddings.embed(persisted)
                await self._store.set_embedding(learning_id, vector)
        except Exception:
            logger.warning(
                "embedding failed for learning %s; it stays keyword-searchable", learning_id
            )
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
        """Similarity-ranked within scope, **merged with** keyword results.

        Not similarity-then-fallback. An early return on any similarity hit is
        wrong for the corpus this feature actually meets: a scope upgraded from
        before the column existed holds legacy rows with `embedding IS NULL`
        beside newly embedded ones, and one embedded row was enough to hide
        every legacy row for good -- including a query that matched a legacy
        row exactly. The same happens to any row whose embedding failed during
        `store`, which the docstring above promises stays keyword-searchable.

        Similarity leads because it is the better ranking when it applies;
        keyword results follow, de-duplicated by id, so the unembedded portion
        of the corpus remains reachable at every point of the migration.
        """
        found: list[Learning] = []
        try:
            vector = await self._embeddings.embed(user_text)
            found = await self._store.find_similar(
                vector,
                org_id=org_id,
                agent_id=agent_id,
                user_id=user_id,
                team_id=team_id,
                max_results=max_results,
            )
        except Exception:
            logger.debug("query embedding failed; keyword results only")

        keyword = await self._store.find_relevant(
            user_text,
            agent_id=agent_id,
            user_id=user_id,
            team_id=team_id,
            org_id=org_id,
            max_results=max_results,
        )

        seen = {learning.id for learning in found if learning.id is not None}
        for learning in keyword:
            if len(found) >= max_results:
                break
            if learning.id is not None and learning.id in seen:
                continue
            found.append(learning)
            if learning.id is not None:
                seen.add(learning.id)
        return found[:max_results]

    # The rest of `LearningStore` is pass-through. Spelled out rather than
    # delegated through `__getattr__`: the protocol is what the container type
    # checks against, and a dynamic forward satisfies the runtime while leaving
    # mypy unable to see any of it -- which is how a store ends up missing a
    # method nobody notices until a caller reaches for it.
    async def mark_used(self, learning_ids: list[int]) -> None:
        await self._store.mark_used(learning_ids)

    async def mark_outcome(
        self, learning_ids: list[int], success: bool, *, org_id: str = ""
    ) -> None:
        await self._store.mark_outcome(learning_ids, success, org_id=org_id)

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[Learning]:
        """Delegate: provenance is the wrapped store's to answer (#709)."""
        return await self._store.produced_by(run_id, org_id=org_id)

    async def check_auto_promotions(
        self,
        threshold: int = 5,
        *,
        org_id: str = "",
        min_confidence: float = DEFAULT_MIN_PROMOTION_CONFIDENCE,
    ) -> list[Learning]:
        return await self._store.check_auto_promotions(
            threshold, org_id=org_id, min_confidence=min_confidence
        )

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
        """Delegate: a promotion is the wrapped store's transaction to run (M4-B2).

        This wrapper adds embeddings, not promotion policy, so the Gauntlet's
        validation provenance is written by `PgLearningStore.promote_learning`
        under the same scope rules as every other write here.
        """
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

    async def list_ineffective(self, min_uses: int) -> list[Learning]:
        """Delegate: the ineffective read is the wrapped store's to answer (#121)."""
        return await self._store.list_ineffective(min_uses)

    async def mark_anti_pattern(
        self, learning_id: int, confidence_floor: float, *, org_id: str = ""
    ) -> bool:
        """Delegate: durability of the reclassification is the store's to keep (#121)."""
        return await self._store.mark_anti_pattern(learning_id, confidence_floor, org_id=org_id)

    async def list_all(self, org_id: str = "", limit: int = 200) -> list[Learning]:
        return await self._store.list_all(org_id, limit)

    async def advance_stage(
        self,
        learning_id: int,
        *,
        to_stage: LearningStage,
        actor: str,
        reason: str = "",
        org_id: str = "",
        authority: Actor = Actor.AGENT,
    ) -> Learning:
        """Delegate: the ladder and its ledger are the wrapped store's.

        The ADR-057 principal is forwarded so the wrapped store's gate
        decides on the caller's authority, not the default.
        """
        return await self._store.advance_stage(
            learning_id,
            to_stage=to_stage,
            actor=actor,
            reason=reason,
            org_id=org_id,
            authority=authority,
        )

    async def stage_history(self, learning_id: int, *, org_id: str = "") -> list[StageTransition]:
        """Delegate: the audit trail is the wrapped store's to answer."""
        return await self._store.stage_history(learning_id, org_id=org_id)

    async def get(self, learning_id: int, *, org_id: str = "") -> Learning | None:
        """Delegate: the point read is the wrapped store's to answer (#120)."""
        return await self._store.get(learning_id, org_id=org_id)

    async def reinforce(
        self, learning_id: int, delta: float = REINFORCE_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        """Delegate: the reinforcement is the wrapped store's transaction (#120)."""
        return await self._store.reinforce(learning_id, delta, org_id=org_id)

    async def contradict(
        self, learning_id: int, delta: float = CONTRADICT_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        """Delegate: the contradiction is the wrapped store's transaction (#120)."""
        return await self._store.contradict(learning_id, delta, org_id=org_id)

    async def supersede(
        self,
        old_id: int,
        replacement: Learning,
        *,
        org_id: str = "",
        actor: Actor = Actor.AGENT,
    ) -> int:
        """Delegate: retire-then-store is the wrapped store's sequencing (#120).

        The ADR-057 principal is forwarded so the wrapped store's gate decides
        on the caller's authority, not the default.
        """
        return await self._store.supersede(old_id, replacement, org_id=org_id, actor=actor)

    async def apply_decay(
        self,
        *,
        now: datetime | None = None,
        half_life_days: float | None = None,
    ) -> int:
        """Delegate: the decay sweep is the wrapped store's to run (#120)."""
        return await self._store.apply_decay(now=now, half_life_days=half_life_days)

    async def consolidate(
        self,
        *,
        org_id: str = "",
        tool_name: str | None = None,
        actor: Actor = Actor.AGENT,
    ) -> list[Learning]:
        """Delegate: consolidation retires rows, so the gate is the store's (#120).

        The ADR-057 principal is forwarded with the call, like `advance_stage`.
        """
        return await self._store.consolidate(org_id=org_id, tool_name=tool_name, actor=actor)


__all__ = ["DurableHybridLearningStore"]
