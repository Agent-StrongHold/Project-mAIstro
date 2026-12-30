"""Bridge adapters: connect Turing's needs to maistro-core subsystems.

Turing needs:
1. Memory — episodic store for self-model, working memory, conversations
2. Security — warden scans on all self-writes and tool results
3. Classifier — for understanding chat messages
4. Router/Providers — pool-based model access (PoolConfig, not ModelConfig)

Each bridge wraps a maistro-core protocol implementation and exposes
the interface Turing expects.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from maistro.security._types import WardenVerdict
from maistro_turing.sync_runner import DEFAULT_SYNC_TIMEOUT_SECONDS, SyncLoopRunner
from maistro_turing.tiers import clamp_weight
from maistro_turing.types import MemoryTier as TierBoundsTier

if TYPE_CHECKING:
    # maistro-core does not ship a py.typed marker yet, so these imports are
    # untyped from mypy's perspective. Owned by another package.
    from maistro.protocols.classifier import IntentClassifier
    from maistro.protocols.llm import LLMClient
    from maistro.protocols.memory import (
        EpisodicStore,
        LearningStore,
    )

logger = logging.getLogger("maistro_turing.bridge")


# ---------------------------------------------------------------- protocols ---
# Turing's internal interfaces — the bridge adapts maistro-core to these.


@runtime_checkable
class TuringMemory(Protocol):
    """What Turing needs from a memory system."""

    async def store_episode(
        self,
        *,
        content: str,
        tier: str,
        source: str = "i_did",
        weight: float = 0.3,
        intent: str = "",
        context: dict[str, Any] | None = None,
    ) -> str: ...

    async def retrieve_episodes(
        self,
        query: str,
        *,
        limit: int = 5,
    ) -> list[dict[str, Any]]: ...

    async def store_learning(
        self,
        *,
        category: str,
        trigger_keys: list[str],
        learning: str,
        tool_name: str = "",
    ) -> int: ...


@runtime_checkable
class TuringSecurity(Protocol):
    """What Turing needs from the canonical security system.

    ``scan_user_input`` accepts the canonical bounded ordered trust-analysis
    context (``WardenContext`` items, plain strings, or role mappings) so a
    payload split across prior session turns is detected at the completing
    turn instead of being scanned one string at a time.
    """

    async def scan_user_input(
        self, content: str, *, context: Sequence[Any] | None = None
    ) -> dict[str, Any]: ...

    async def scan_self_write(self, content: str, *, kind: str = "") -> dict[str, Any]: ...

    async def scan_tool_result(self, content: str, *, tool_name: str = "") -> dict[str, Any]: ...


@runtime_checkable
class TuringProvider(Protocol):
    """What Turing needs from the provider system.

    Turing uses pools (PoolConfig with window/quota) NOT ModelConfig/RouterEngine.
    The bridge translates between the two abstractions.
    """

    def complete(self, prompt: str, *, max_tokens: int | None = None, pool: str = "") -> str: ...

    async def acomplete(
        self, prompt: str, *, max_tokens: int | None = None, pool: str = ""
    ) -> str: ...


@dataclass(frozen=True)
class PoolConfig:
    """A single provider pool with its own quota window and quality weight.

    Translates Turing's pool concept to maistro-core's model selection.
    """

    pool_name: str
    model: str
    window_kind: str
    window_duration_seconds: int
    tokens_allowed: int
    quality_weight: float = 1.0
    role: str = "chat"


@runtime_checkable
class TuringClassifier(Protocol):
    """What Turing needs from the intent classifier."""

    async def classify_message(
        self,
        message: str,
        *,
        task_types: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...


# ------------------------------------------------------------ bridges --------


def _clamped_tier_weight(tier: str, weight: float) -> tuple[float, TierBoundsTier]:
    """Reject a non-real weight, then clamp it to the tier's declared bounds."""
    if isinstance(weight, bool) or not isinstance(weight, (int, float)):
        raise TypeError(f"weight must be a real number, got {type(weight).__name__}")
    # Turing's tier enum carries the declared weight bounds (tiers.py);
    # the core enum is what the episodic store persists. Same values,
    # deliberately distinct types — each name is converted once, and an
    # unknown tier fails the write here.
    canonical_tier = TierBoundsTier(tier)
    return clamp_weight(canonical_tier, weight), canonical_tier


def _episode_scope(scope: str | None, memory_scope: Any) -> Any:
    """Blank keeps the bridge's historical agent scope; unknown names fail."""
    if not scope:
        return memory_scope.AGENT
    return memory_scope(scope)


class TuringMemoryBridge:
    """Wraps maistro-core EpisodicStore + LearningStore for Turing's memory needs."""

    def __init__(
        self,
        episodic_store: EpisodicStore | None = None,
        learning_store: LearningStore | None = None,
    ) -> None:
        self._episodic = episodic_store
        self._learnings = learning_store

    async def store_episode(
        self,
        *,
        content: str,
        tier: str,
        source: str = "i_did",
        weight: float = 0.3,
        intent: str = "",
        context: dict[str, Any] | None = None,
        user_id: str | None = None,
        project_id: str | None = None,
        scope: str | None = None,
        agent_id: str | None = None,
        run_id: str | None = None,
        node_run_id: str | None = None,
        attempt_id: str | None = None,
    ) -> str:
        """The single validated write seam for Turing episodic memories.

        Every Turing memory write (actor self-writes, chat capture, producers)
        passes through here, so the documented tier-weight safeguard is
        enforced exactly once, before persistence (#859): the tier name must
        resolve to a canonical ``MemoryTier``, the weight must be a finite
        real number, and it is clamped into the tier's declared bounds by
        ``clamp_weight``. Out-of-range proposals are clamped; malformed ones
        (wrong type, non-finite, unknown tier) fail the write.

        ``agent_id`` is the authoritative owner. The store refuses a write
        with a blank owner. ``user_id`` is a provenance contributor, and
        ``project_id`` selects project scope when it is non-empty.

        ``run_id``/``node_run_id``/``attempt_id`` name the execution that
        produced the memory (ADR-090226-9c3f): what the caller names wins,
        what it leaves blank comes from the ambient execution context inside
        the store, and a write with neither stores absence. Writers that know
        their producing Run — or replay one — name it; the tier/weight
        validation above is unchanged by the naming.

        ``scope`` selects the canonical visibility scope the row carries
        (``user`` with ``user_id`` is how a principal-scoped cognitive trace
        is written so the principal's own scope-filtered reads find it);
        blank keeps the ``MemoryScope.AGENT`` default the bridge has always
        written. ``agent_id`` attributes the row to a canonical Agent when
        the caller names one. Both resolve against ``maistro.types.memory``
        before persistence — an unknown scope fails the write, like an
        unknown tier.
        """
        if self._episodic is None:
            logger.warning("no episodic store configured; memory write dropped")
            return ""
        from maistro.types.memory import (
            EpisodicMemory,
        )
        from maistro.types.memory import (
            MemoryTier as CoreMemoryTier,
        )

        clamped, canonical_tier = _clamped_tier_weight(tier, weight)

        from maistro.types.memory import MemoryScope

        mem = EpisodicMemory(
            content=content,
            tier=CoreMemoryTier(canonical_tier.value),
            source=source,
            weight=clamped,
            context=context or {},
            user_id=user_id,
            project_id=project_id or "",
            scope=_episode_scope(scope, MemoryScope),
            agent_id=agent_id or "",
            run_id=run_id or "",
            node_run_id=node_run_id or "",
            attempt_id=attempt_id or "",
        )
        return str(await self._episodic.store(mem))

    async def retrieve_episodes(
        self,
        query: str,
        *,
        limit: int = 5,
        user_id: str | None = None,
        agent_id: str | None = None,
        project_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve episodic memories owned by one Agent.

        A read with no ``agent_id`` returns nothing. ``user_id`` is the
        acting principal; when it is omitted the Agent id stands in as the
        principal. Project rows are reachable only when ``project_id`` names
        that project.
        """
        if self._episodic is None:
            return []
        owner = (agent_id or "").strip()
        if not owner:
            return []
        from maistro.memory.scopes import MemoryAccess

        results = await self._episodic.retrieve(
            query,
            access=MemoryAccess(
                agent_id=owner,
                principal_id=user_id or owner,
                project_id=project_id,
            ),
            limit=limit,
        )
        return [
            {
                "memory_id": m.memory_id,
                "content": m.content,
                "tier": m.tier.value,
                "weight": m.weight,
                "created_at": m.created_at.isoformat(),
            }
            for m in results
        ]

    async def store_learning(
        self,
        *,
        category: str,
        trigger_keys: list[str],
        learning: str,
        tool_name: str = "",
    ) -> int:
        if self._learnings is None:
            logger.warning("no learning store configured; learning write dropped")
            return 0
        from maistro.types.memory import Learning

        lrn = Learning(
            category=category,
            trigger_keys=trigger_keys,
            learning=learning,
            tool_name=tool_name,
        )
        return int(await self._learnings.store(lrn))


class TuringSecurityBridge:
    """Adapt the canonical Warden without changing its policy semantics."""

    def __init__(
        self,
        warden: Any,
        *,
        audit_hook: Callable[[Any, str, str], Awaitable[None]] | None = None,
    ) -> None:
        if warden is None:
            raise RuntimeError("canonical Warden is required for Turing security")
        self._warden = warden
        self._audit_hook = audit_hook

    async def _scan(
        self,
        content: str,
        boundary: str,
        *,
        failure: str,
        context: Sequence[Any] | None = None,
    ) -> dict[str, Any]:
        try:
            # The context is only forwarded when non-empty, so wardens and
            # test doubles implementing the pre-#1158 single-string seam keep
            # working on first turns; the canonical Warden aggregates it.
            if context:
                result = self._warden.scan(content, boundary, context=context)
            else:
                result = self._warden.scan(content, boundary)
            if inspect.isawaitable(result):
                result = await result
            return await self._finish_scan(result, content, boundary)
        except Exception:
            # A protected boundary cannot become an implicit allow when the
            # canonical detector is unavailable or malformed.
            logger.exception("warden scan failed for %s", failure)
            result = WardenVerdict(clean=False, blocked=True, flags=("warden_unavailable",))
            return await self._finish_scan(result, content, boundary)

    async def _finish_scan(self, result: Any, content: str, boundary: str) -> dict[str, Any]:
        if self._audit_hook is not None:
            try:
                await self._audit_hook(result, content, boundary)
            except Exception:
                logger.exception("security audit failed for %s", boundary)
                return {"verdict": "blocked", "flags": ["security_audit_unavailable"]}
        return {
            "verdict": "blocked" if not result.clean else "allowed",
            "flags": list(getattr(result, "flags", [])),
        }

    async def scan_user_input(
        self, content: str, *, context: Sequence[Any] | None = None
    ) -> dict[str, Any]:
        return await self._scan(content, "user_input", failure="user input", context=context)

    async def scan_self_write(self, content: str, *, kind: str = "") -> dict[str, Any]:
        return await self._scan(content, "user_input", failure="self-write")

    async def scan_tool_result(self, content: str, *, tool_name: str = "") -> dict[str, Any]:
        return await self._scan(content, "tool_result", failure="tool result")


class TuringProviderBridge:
    """Wraps maistro-core's LLMClient for Turing's pool-based model access.

    Turing uses PoolConfig (model + window/quota) NOT ModelConfig/RouterEngine.
    The bridge maps pool_name → model string and delegates to LLMClient.complete().
    """

    def __init__(
        self,
        llm_client: LLMClient | None = None,
        pools: list[PoolConfig] | None = None,
        *,
        sync_timeout_seconds: float = DEFAULT_SYNC_TIMEOUT_SECONDS,
    ) -> None:
        self._client = llm_client
        self._pools: dict[str, PoolConfig] = {}
        if pools:
            for p in pools:
                self._pools[p.pool_name] = p
        self._default_pool = pools[0] if pools else None
        # Dedicated thread/loop boundary for sync callers (#397): bounded
        # wait, cancellation propagation, reentrancy rejection. Async callers
        # must use `acomplete` so they never occupy their loop waiting.
        self._sync_runner = SyncLoopRunner(
            timeout=sync_timeout_seconds,
            name="turing-provider-sync",
        )

    def register_pool(self, pool: PoolConfig) -> None:
        self._pools[pool.pool_name] = pool
        if self._default_pool is None:
            self._default_pool = pool

    def complete(self, prompt: str, *, max_tokens: int | None = None, pool: str = "") -> str:
        """Synchronous completion through the dedicated sync-loop boundary.

        The coroutine runs on the bridge's own loop thread (never the
        caller's), the wait is bounded by ``sync_timeout_seconds``, and a
        timed-out call cancels the underlying work (#397). A reentrant call
        from the runner's own loop raises immediately instead of deadlocking.
        """
        if self._client is None:
            raise RuntimeError("no LLM client configured")
        pool_cfg = self._pools.get(pool) if pool else self._default_pool
        model = pool_cfg.model if pool_cfg else ""

        coro = self._client.complete(
            messages=[{"role": "user", "content": prompt}],
            model=model,
            max_tokens=max_tokens,
        )
        result = self._sync_runner.run(coro)
        choices = result.get("choices", [])
        if choices:
            return str(choices[0].get("message", {}).get("content", ""))
        return ""

    async def acomplete(self, prompt: str, *, max_tokens: int | None = None, pool: str = "") -> str:
        if self._client is None:
            raise RuntimeError("no LLM client configured")
        pool_cfg = self._pools.get(pool) if pool else self._default_pool
        model = pool_cfg.model if pool_cfg else ""
        result = await self._client.complete(
            messages=[{"role": "user", "content": prompt}],
            model=model,
            max_tokens=max_tokens,
        )
        choices = result.get("choices", [])
        if choices:
            return str(choices[0].get("message", {}).get("content", ""))
        return ""

    def close(self) -> None:
        """Cancel outstanding sync-bridge work and stop the dedicated loop."""
        self._sync_runner.close()

    def pool_names(self) -> list[str]:
        return list(self._pools.keys())

    def quality_weights(self) -> dict[str, float]:
        return {name: p.quality_weight for name, p in self._pools.items()}


class TuringClassifierBridge:
    """Wraps maistro-core's IntentClassifier for Turing's chat understanding."""

    def __init__(self, classifier: IntentClassifier | None = None) -> None:
        self._classifier = classifier

    async def classify_message(
        self,
        message: str,
        *,
        task_types: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self._classifier is None:
            return {"task_type": "general", "complexity": 0.5, "priority": "normal"}
        try:
            intent = await self._classifier.classify(
                messages=[{"role": "user", "content": message}],
                task_types=task_types or {},
            )
            return {
                "task_type": getattr(intent, "task_type", "general"),
                "complexity": getattr(intent, "complexity", 0.5),
                "priority": getattr(intent, "priority", "normal"),
            }
        except Exception:
            logger.exception("classifier failed")
            return {"task_type": "general", "complexity": 0.5, "priority": "normal"}
