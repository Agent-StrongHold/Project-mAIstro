"""Tests for bridge.py: adapters between Turing and maistro-core subsystems."""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from maistro_turing.bridge import (
    PoolConfig,
    TuringClassifier,
    TuringClassifierBridge,
    TuringMemory,
    TuringMemoryBridge,
    TuringProvider,
    TuringProviderBridge,
    TuringSecurity,
    TuringSecurityBridge,
)

# ---------------------------------------------------------------- fakes ------


class FakeEpisodicStore:
    def __init__(self) -> None:
        self.stored: list[Any] = []
        self.last_user_id: str | None = None
        self.last_agent_id: str | None = None

    async def store(self, memory: Any) -> str:
        self.stored.append(memory)
        return "mem-1"

    async def retrieve(self, query: str, *, access: Any = None, limit: int = 5) -> list[Any]:
        from maistro.types.memory import EpisodicMemory, MemoryTier

        self.last_user_id = None if access is None else access.principal_id
        self.last_agent_id = None if access is None else access.agent_id

        return [
            EpisodicMemory(
                memory_id=f"mem-{i}",
                tier=MemoryTier.OBSERVATION,
                content=f"{query}-{i}",
                weight=0.3,
                user_id=self.last_user_id,
                agent_id=self.last_agent_id or "",
            )
            for i in range(min(limit, 2))
        ]


class FakeLearningStore:
    def __init__(self) -> None:
        self.stored: list[Any] = []

    async def store(self, learning: Any) -> int:
        self.stored.append(learning)
        return 42


class FakeWardenResult:
    def __init__(self, clean: bool, blocked: bool, flags: list[str]) -> None:
        self.clean = clean
        self.blocked = blocked
        self.flags = flags


class FakeWarden:
    """Quacks like ``Warden.scan(content, boundary) -> WardenVerdict``."""

    def __init__(self, verdict: str = "allowed", flags: list[str] | None = None) -> None:
        self._clean = verdict == "allowed"
        self._blocked = verdict == "blocked"
        self._flags = flags or []
        self.scan_calls: list[tuple[str, str]] = []

    async def scan(self, content: str, boundary: str = "") -> FakeWardenResult:
        self.scan_calls.append((content, boundary))
        return FakeWardenResult(self._clean, self._blocked, self._flags)


class RaisingWarden:
    async def scan(self, content: str, boundary: str = "") -> FakeWardenResult:
        raise RuntimeError("warden exploded")


class ContextWarden:
    """Warden double that records the #1158 analysis-context kwarg."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def scan(
        self, content: str, boundary: str = "", *, context: Any = None
    ) -> FakeWardenResult:
        self.calls.append({"content": content, "boundary": boundary, "context": context})
        return FakeWardenResult(True, False, [])


class FakeLLMClient:
    def __init__(self, content: str = "hello") -> None:
        self._content = content
        self.calls: list[dict[str, Any]] = []

    async def complete(
        self, messages: list[dict[str, Any]], model: str = "", max_tokens: int | None = None
    ) -> dict[str, Any]:
        self.calls.append({"messages": messages, "model": model, "max_tokens": max_tokens})
        return {"choices": [{"message": {"content": self._content}}]}


class EmptyChoicesLLMClient:
    async def complete(
        self, messages: list[dict[str, Any]], model: str = "", max_tokens: int | None = None
    ) -> dict[str, Any]:
        return {"choices": []}


class FakeIntent:
    def __init__(self, task_type: str, complexity: float, priority: str) -> None:
        self.task_type = task_type
        self.complexity = complexity
        self.priority = priority


class FakeClassifier:
    def __init__(self, intent: FakeIntent) -> None:
        self._intent = intent

    async def classify(
        self, messages: list[dict[str, Any]], task_types: dict[str, Any]
    ) -> FakeIntent:
        return self._intent


class RaisingClassifier:
    async def classify(
        self, messages: list[dict[str, Any]], task_types: dict[str, Any]
    ) -> FakeIntent:
        raise RuntimeError("classifier exploded")


# --------------------------------------------------------- TuringMemoryBridge


class TestTuringMemoryBridge:
    async def test_store_episode_with_no_store_returns_empty_string(self) -> None:
        bridge = TuringMemoryBridge()
        result = await bridge.store_episode(content="x", tier="observation")
        assert result == ""

    async def test_store_episode_delegates_to_episodic_store(self) -> None:
        store = FakeEpisodicStore()
        bridge = TuringMemoryBridge(episodic_store=store)
        result = await bridge.store_episode(
            content="I did a thing",
            tier="observation",
            source="i_did",
            weight=0.4,
            intent="testing",
            context={"k": "v"},
        )
        assert result == "mem-1"
        assert len(store.stored) == 1
        mem = store.stored[0]
        assert mem.content == "I did a thing"
        assert mem.weight == 0.4
        assert mem.context == {"k": "v"}

    async def test_store_episode_clamps_out_of_range_weight_at_the_write_seam(self) -> None:
        """The documented clamp_weight safeguard is ON the write path (#859).

        An over-range proposal persists at its tier's upper bound, an
        under-range one at its lower bound — clamped exactly once, here, not
        wherever a caller happens to remember to clamp.
        """
        store = FakeEpisodicStore()
        bridge = TuringMemoryBridge(episodic_store=store)

        await bridge.store_episode(content="hot take", tier="observation", weight=999.0)
        assert store.stored[-1].weight == 0.5  # observation upper bound

        await bridge.store_episode(content="cold take", tier="observation", weight=-3.0)
        assert store.stored[-1].weight == 0.1  # observation lower bound

        await bridge.store_episode(content="wisdom", tier="wisdom", weight=0.2)
        assert store.stored[-1].weight == 0.9  # wisdom lower bound

    async def test_store_episode_refuses_malformed_weights_and_tiers(self) -> None:
        """Type/range constraints fail the write instead of laundering values."""
        store = FakeEpisodicStore()
        bridge = TuringMemoryBridge(episodic_store=store)

        with pytest.raises(ValueError, match="finite"):
            await bridge.store_episode(content="x", tier="observation", weight=float("nan"))
        with pytest.raises(ValueError, match="finite"):
            await bridge.store_episode(content="x", tier="observation", weight=float("inf"))
        with pytest.raises(TypeError, match="real number"):
            await bridge.store_episode(content="x", tier="observation", weight="0.4")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="real number"):
            await bridge.store_episode(content="x", tier="observation", weight=True)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="not-a-tier"):
            await bridge.store_episode(content="x", tier="not-a-tier", weight=0.4)
        # Nothing malformed reached the store.
        assert store.stored == []

    async def test_retrieve_episodes_with_no_store_returns_empty_list(self) -> None:
        bridge = TuringMemoryBridge()
        result = await bridge.retrieve_episodes("query")
        assert result == []

    async def test_retrieve_episodes_delegates_and_shapes_output(self) -> None:
        store = FakeEpisodicStore()
        bridge = TuringMemoryBridge(episodic_store=store)
        result = await bridge.retrieve_episodes("query", limit=2, agent_id="agent-7")
        assert len(result) == 2
        assert result[0]["memory_id"] == "mem-0"
        assert result[0]["content"] == "query-0"
        assert result[0]["tier"] == "observation"
        assert result[0]["weight"] == 0.3
        assert isinstance(result[0]["created_at"], str)
        assert store.last_agent_id == "agent-7"

        # A read with no owning Agent returns nothing and does not query again.
        store.last_agent_id = None
        assert await bridge.retrieve_episodes("query") == []
        assert store.last_agent_id is None

    async def test_store_episode_carries_principal_provenance(self) -> None:
        """Scoped writes persist the caller's identity on the row (#859).

        Blank-scope rows are indistinguishable across principals in a shared
        episodic store, so the write seam must accept — and set — the
        caller's canonical user/project provenance.
        """
        store = FakeEpisodicStore()
        bridge = TuringMemoryBridge(episodic_store=store)

        await bridge.store_episode(
            content="scoped capture",
            tier="observation",
            user_id="user-7",
            project_id="proj-9",
        )
        mem = store.stored[-1]
        assert mem.user_id == "user-7"
        assert mem.project_id == "proj-9"

        # The unscoped path keeps blank provenance rather than guessing one.
        await bridge.store_episode(content="unscoped capture", tier="observation")
        mem = store.stored[-1]
        assert mem.user_id is None
        assert mem.project_id == ""

    async def test_retrieve_episodes_scopes_reads_to_the_calling_principal(self) -> None:
        """Scoped reads pass the caller's identity to the store's filter (#859).

        Retrieval without a scope filter would surface every principal's
        episodes to everyone; the scope filter is how one Workspace's reads
        stay inside its own cognitive history.
        """
        store = FakeEpisodicStore()
        bridge = TuringMemoryBridge(episodic_store=store)

        result = await bridge.retrieve_episodes("query", user_id="user-7", agent_id="agent-7")
        assert len(result) == 2
        assert store.last_user_id == "user-7"
        assert store.last_agent_id == "agent-7"
        assert all(item["content"].startswith("query") for item in result)

    async def test_store_learning_with_no_store_returns_zero(self) -> None:
        bridge = TuringMemoryBridge()
        result = await bridge.store_learning(
            category="general", trigger_keys=["k"], learning="learned"
        )
        assert result == 0

    async def test_store_learning_delegates_to_learning_store(self) -> None:
        store = FakeLearningStore()
        bridge = TuringMemoryBridge(learning_store=store)
        result = await bridge.store_learning(
            category="general",
            trigger_keys=["a", "b"],
            learning="learned something",
            tool_name="grep",
        )
        assert result == 42
        assert len(store.stored) == 1
        lrn = store.stored[0]
        assert lrn.category == "general"
        assert lrn.trigger_keys == ["a", "b"]
        assert lrn.learning == "learned something"
        assert lrn.tool_name == "grep"


# ------------------------------------------------------- TuringSecurityBridge


class TestTuringSecurityBridge:
    def test_missing_warden_is_rejected(self) -> None:
        with pytest.raises(RuntimeError, match="canonical Warden is required"):
            TuringSecurityBridge(None)

    async def test_scan_self_write_delegates_to_warden(self) -> None:
        warden = FakeWarden(verdict="blocked", flags=["pii"])
        bridge = TuringSecurityBridge(warden=warden)
        result = await bridge.scan_self_write("content", kind="blog")
        assert result == {"verdict": "blocked", "flags": ["pii"]}
        assert warden.scan_calls == [("content", "user_input")]

    async def test_scan_self_write_fails_closed_when_warden_raises(self) -> None:
        bridge = TuringSecurityBridge(warden=RaisingWarden())
        result = await bridge.scan_self_write("content", kind="blog")
        assert result == {"verdict": "blocked", "flags": ["warden_unavailable"]}

    async def test_scan_user_input_delegates_to_warden(self) -> None:
        warden = FakeWarden(verdict="allowed")
        bridge = TuringSecurityBridge(warden=warden)
        result = await bridge.scan_user_input("content")
        assert result == {"verdict": "allowed", "flags": []}
        assert warden.scan_calls == [("content", "user_input")]

    async def test_scan_user_input_forwards_context_to_warden(self) -> None:
        """The #1158 seam: a caller-supplied bounded ordered context reaches
        the canonical Warden unchanged, and an absent context stays absent so
        pre-#1158 warden seams keep working."""
        from maistro.security.warden.detector import WardenContext

        warden = ContextWarden()
        bridge = TuringSecurityBridge(warden=warden)
        context = [
            WardenContext(
                content="prior turn", provenance="untrusted", boundary="conversation:user"
            )
        ]

        result = await bridge.scan_user_input("current", context=context)

        assert result == {"verdict": "allowed", "flags": []}
        assert warden.calls == [
            {"content": "current", "boundary": "user_input", "context": context}
        ]

    async def test_scan_tool_result_delegates_to_warden(self) -> None:
        warden = FakeWarden(verdict="allowed", flags=[])
        bridge = TuringSecurityBridge(warden=warden)
        result = await bridge.scan_tool_result("content", tool_name="grep")
        assert result == {"verdict": "allowed", "flags": []}
        assert warden.scan_calls == [("content", "tool_result")]

    async def test_scan_tool_result_blocks_on_unclean_verdict(self) -> None:
        """Real ``Warden.scan`` returns clean=False/blocked=False for a single-flag
        (suspicious-but-not-hard-blocked) verdict; the bridge must still report it
        as blocked rather than assuming allowed."""
        warden = FakeWarden(verdict="suspicious", flags=["injection"])
        bridge = TuringSecurityBridge(warden=warden)
        result = await bridge.scan_tool_result("content", tool_name="grep")
        assert result == {"verdict": "blocked", "flags": ["injection"]}

    async def test_scan_tool_result_fails_closed_when_warden_raises(self) -> None:
        bridge = TuringSecurityBridge(warden=RaisingWarden())
        result = await bridge.scan_tool_result("content", tool_name="grep")
        assert result == {"verdict": "blocked", "flags": ["warden_unavailable"]}

    async def test_unauditable_verdict_is_blocked_not_allowed(self) -> None:
        """An audit hook failure must not turn a scanned verdict into an allow."""

        async def failing_hook(_result: Any, _content: str, _boundary: str) -> None:
            raise RuntimeError("audit sink down")

        bridge = TuringSecurityBridge(warden=FakeWarden(verdict="allowed"), audit_hook=failing_hook)

        result = await bridge.scan_user_input("content")

        assert result == {"verdict": "blocked", "flags": ["security_audit_unavailable"]}

    async def test_audited_verdict_returns_the_warden_result(self) -> None:
        seen: list[tuple[Any, str, str]] = []

        async def hook(result: Any, content: str, boundary: str) -> None:
            seen.append((result, content, boundary))

        bridge = TuringSecurityBridge(warden=FakeWarden(verdict="allowed"), audit_hook=hook)

        result = await bridge.scan_user_input("content")

        assert result == {"verdict": "allowed", "flags": []}
        assert len(seen) == 1
        assert seen[0][1] == "content"
        assert seen[0][2] == "user_input"


# ------------------------------------------------------- TuringProviderBridge


class TestTuringProviderBridge:
    def test_complete_raises_without_client(self) -> None:
        bridge = TuringProviderBridge()
        with pytest.raises(RuntimeError, match="no LLM client configured"):
            bridge.complete("prompt")

    async def test_acomplete_raises_without_client(self) -> None:
        bridge = TuringProviderBridge()
        with pytest.raises(RuntimeError, match="no LLM client configured"):
            await bridge.acomplete("prompt")

    async def test_acomplete_uses_default_pool_when_no_pool_named(self) -> None:
        client = FakeLLMClient(content="reply text")
        pool = PoolConfig(
            pool_name="primary",
            model="gpt-test",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=1000,
        )
        bridge = TuringProviderBridge(llm_client=client, pools=[pool])
        result = await bridge.acomplete("hello", max_tokens=50)
        assert result == "reply text"
        assert client.calls[0]["model"] == "gpt-test"
        assert client.calls[0]["max_tokens"] == 50

    async def test_acomplete_selects_named_pool(self) -> None:
        client = FakeLLMClient(content="reply")
        pool_a = PoolConfig(
            pool_name="a",
            model="model-a",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
        )
        pool_b = PoolConfig(
            pool_name="b",
            model="model-b",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
        )
        bridge = TuringProviderBridge(llm_client=client, pools=[pool_a, pool_b])
        await bridge.acomplete("hi", pool="b")
        assert client.calls[0]["model"] == "model-b"

    async def test_acomplete_unknown_pool_name_falls_back_to_empty_model(self) -> None:
        client = FakeLLMClient(content="reply")
        pool_a = PoolConfig(
            pool_name="a",
            model="model-a",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
        )
        bridge = TuringProviderBridge(llm_client=client, pools=[pool_a])
        await bridge.acomplete("hi", pool="nonexistent")
        # pool name not found -> pools.get returns None -> model falls back to ""
        assert client.calls[0]["model"] == ""

    async def test_acomplete_empty_choices_returns_empty_string(self) -> None:
        bridge = TuringProviderBridge(llm_client=EmptyChoicesLLMClient())
        result = await bridge.acomplete("hi")
        assert result == ""

    def test_complete_runs_coro_when_no_running_loop(self) -> None:
        client = FakeLLMClient(content="sync reply")
        bridge = TuringProviderBridge(llm_client=client)
        result = bridge.complete("prompt", max_tokens=10)
        assert result == "sync reply"

    def test_complete_empty_choices_returns_empty_string(self) -> None:
        bridge = TuringProviderBridge(llm_client=EmptyChoicesLLMClient())
        result = bridge.complete("prompt")
        assert result == ""

    async def test_complete_runs_in_thread_pool_when_loop_is_running(self) -> None:
        # complete() is sync, but when called from inside a running event loop
        # (e.g. from sync code invoked by an async caller) it must offload the
        # coroutine to a thread pool rather than raising "asyncio.run() cannot
        # be called from a running event loop". This test runs inside pytest's
        # event loop (asyncio_mode=auto), so calling complete() directly here
        # exercises the get_running_loop()-succeeds branch.
        client = FakeLLMClient(content="threaded reply")
        bridge = TuringProviderBridge(llm_client=client)
        result = bridge.complete("prompt", max_tokens=5)
        assert result == "threaded reply"
        assert client.calls[0]["max_tokens"] == 5

    def test_register_pool_adds_and_sets_default_when_empty(self) -> None:
        bridge = TuringProviderBridge()
        assert bridge.pool_names() == []
        pool = PoolConfig(
            pool_name="p1",
            model="m1",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
            quality_weight=0.8,
        )
        bridge.register_pool(pool)
        assert bridge.pool_names() == ["p1"]
        assert bridge.quality_weights() == {"p1": 0.8}

    def test_register_pool_does_not_override_existing_default(self) -> None:
        pool_a = PoolConfig(
            pool_name="a",
            model="model-a",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
        )
        bridge = TuringProviderBridge(pools=[pool_a])
        client = FakeLLMClient(content="from default")
        bridge._client = client  # type: ignore[attr-defined]
        pool_b = PoolConfig(
            pool_name="b",
            model="model-b",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
        )
        bridge.register_pool(pool_b)
        result = bridge.complete("prompt")
        assert result == "from default"
        assert client.calls[0]["model"] == "model-a"

    def test_quality_weights_multiple_pools(self) -> None:
        pool_a = PoolConfig(
            pool_name="a",
            model="model-a",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
            quality_weight=1.5,
        )
        pool_b = PoolConfig(
            pool_name="b",
            model="model-b",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
            quality_weight=0.5,
        )
        bridge = TuringProviderBridge(pools=[pool_a, pool_b])
        assert bridge.quality_weights() == {"a": 1.5, "b": 0.5}


# --------------------------------------------------- TuringClassifierBridge


class TestTuringClassifierBridge:
    async def test_classify_message_with_no_classifier_returns_default(self) -> None:
        bridge = TuringClassifierBridge()
        result = await bridge.classify_message("hello")
        assert result == {"task_type": "general", "complexity": 0.5, "priority": "normal"}

    async def test_classify_message_delegates_to_classifier(self) -> None:
        intent = FakeIntent(task_type="code_review", complexity=0.9, priority="high")
        bridge = TuringClassifierBridge(classifier=FakeClassifier(intent))
        result = await bridge.classify_message("review this", task_types={"code_review": {}})
        assert result == {"task_type": "code_review", "complexity": 0.9, "priority": "high"}

    async def test_classify_message_swallows_classifier_exception(self) -> None:
        bridge = TuringClassifierBridge(classifier=RaisingClassifier())
        result = await bridge.classify_message("hello")
        assert result == {"task_type": "general", "complexity": 0.5, "priority": "normal"}


class TestBridgeProtocolsDefaultsAndChoices:
    async def test_protocols_kwonly_defaults_blocked_verdict_choices_and_classifier_forwarding(
        self,
    ) -> None:
        # @runtime_checkable on all 4 Protocols
        mem_bridge = TuringMemoryBridge()
        sec_bridge = TuringSecurityBridge(warden=FakeWarden())
        prov_bridge = TuringProviderBridge()
        clf_bridge = TuringClassifierBridge()
        assert isinstance(mem_bridge, TuringMemory)
        assert isinstance(sec_bridge, TuringSecurity)
        assert isinstance(prov_bridge, TuringProvider)
        assert isinstance(clf_bridge, TuringClassifier)

        # PoolConfig frozen + default quality_weight == 1.0
        pool_a = PoolConfig(
            pool_name="a",
            model="model-a",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
        )
        pool_b = PoolConfig(
            pool_name="b",
            model="model-b",
            window_kind="rolling",
            window_duration_seconds=60,
            tokens_allowed=100,
        )
        assert pool_a.quality_weight == 1.0
        with pytest.raises(FrozenInstanceError):
            pool_a.model = "other"  # type: ignore[misc]

        # Keyword-only signatures & numeric defaults across protocols and concrete bridges
        for fn, param, expected_default in (
            (TuringMemory.store_episode, "weight", 0.3),
            (TuringMemory.retrieve_episodes, "limit", 5),
            (TuringMemory.store_learning, "category", inspect.Parameter.empty),
            (TuringSecurity.scan_user_input, "context", None),
            (TuringSecurity.scan_self_write, "kind", ""),
            (TuringSecurity.scan_tool_result, "tool_name", ""),
            (TuringProvider.complete, "max_tokens", None),
            (TuringProvider.acomplete, "max_tokens", None),
            (TuringClassifier.classify_message, "task_types", None),
            (TuringMemoryBridge.store_episode, "weight", 0.3),
            (TuringMemoryBridge.retrieve_episodes, "limit", 5),
            (TuringMemoryBridge.store_learning, "category", inspect.Parameter.empty),
            (TuringSecurityBridge._scan, "failure", inspect.Parameter.empty),
            (TuringSecurityBridge.scan_user_input, "context", None),
            (TuringSecurityBridge.scan_self_write, "kind", ""),
            (TuringSecurityBridge.scan_tool_result, "tool_name", ""),
            (TuringProviderBridge.complete, "max_tokens", None),
            (TuringProviderBridge.acomplete, "max_tokens", None),
            (TuringClassifierBridge.classify_message, "task_types", None),
        ):
            p = inspect.signature(fn).parameters[param]
            assert p.kind is inspect.Parameter.KEYWORD_ONLY, f"{fn}.{param} not kwonly"
            if expected_default is not inspect.Parameter.empty:
                assert p.default == expected_default, f"{fn}.{param} default mismatch"

        # Raising warden produces WardenVerdict(blocked=True) seen by audit_hook
        audited: list[Any] = []

        async def _audit(verdict: Any, content: str, boundary: str) -> None:
            audited.append(verdict)

        sec_raising = TuringSecurityBridge(warden=RaisingWarden(), audit_hook=_audit)
        res_sec = await sec_raising.scan_user_input("hi")
        assert res_sec["verdict"] == "blocked"
        assert audited[0].blocked is True

        # Multi-pool default picks pools[0] (not pools[-1]) and multi-choice picks choices[0]
        class _TwoChoicesLLM:
            def __init__(self) -> None:
                self.models: list[str] = []

            async def complete(
                self,
                messages: list[dict[str, Any]],
                model: str = "",
                max_tokens: int | None = None,
            ) -> dict[str, Any]:
                self.models.append(model)
                return {
                    "choices": [
                        {"message": {"content": "first"}},
                        {"message": {"content": "second"}},
                    ]
                }

        llm = _TwoChoicesLLM()
        pb = TuringProviderBridge(llm_client=llm, pools=[pool_a, pool_b])
        try:
            assert pb.complete("p") == "first"
            assert await pb.acomplete("p") == "first"
            assert llm.models == ["model-a", "model-a"]
        finally:
            pb.close()

        # Classifier forwards non-empty task_types (kills or -> and) and defaults missing complexity to 0.5
        seen_task_types: list[dict[str, Any]] = []

        class _MinimalIntent:
            task_type = "ops"
            priority = "low"

        class _SpyClassifier:
            async def classify(
                self, messages: list[dict[str, Any]], task_types: dict[str, Any]
            ) -> _MinimalIntent:
                seen_task_types.append(task_types)
                return _MinimalIntent()

        cb = TuringClassifierBridge(classifier=_SpyClassifier())
        out = await cb.classify_message("hi", task_types={"ops": {"desc": "x"}})
        assert seen_task_types == [{"ops": {"desc": "x"}}]
        assert out == {"task_type": "ops", "complexity": 0.5, "priority": "low"}
