"""Tests for ContextBuilder: soul + learnings + episodic assembly with token budgeting."""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from typing import Any

import pytest

from maistro.agents.context_builder import (
    _DEFAULT_SYSTEM_TOKEN_BUDGET,
    ContextBuilder,
    _append_memory_block,
    _apply_learnings,
    _assemble_messages,
    _estimate_tokens,
    _render_learnings_block,
    inject_cache_breakpoints,
)
from maistro.types.agent import AgentIdentity


def test_estimate_tokens_divides_chars_by_four() -> None:
    assert _estimate_tokens("x" * 40) == 10


class _FakePromptManager:
    def __init__(self, prompts: dict[str, str] | None = None) -> None:
        self._prompts = prompts or {}
        self.calls: list[str] = []

    async def get(self, name: str) -> str:
        self.calls.append(name)
        return self._prompts.get(name, "")


@dataclass
class _Learning:
    learning: str
    id: int | None = None
    rca_category: str | None = None


@dataclass
class _FakeLearningStore:
    promoted: list[_Learning] = field(default_factory=list)
    relevant: list[_Learning] = field(default_factory=list)
    promoted_calls: list[dict[str, Any]] = field(default_factory=list)
    relevant_calls: list[dict[str, Any]] = field(default_factory=list)

    async def get_promoted(
        self,
        *,
        org_id: str,
        team_id: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[_Learning]:
        self.promoted_calls.append(
            {
                "org_id": org_id,
                "team_id": team_id,
                "user_id": user_id,
                "agent_id": agent_id,
            }
        )
        return self.promoted

    async def find_relevant(
        self,
        text: str,
        *,
        agent_id: str,
        user_id: str | None = None,
        team_id: str | None = None,
        org_id: str,
    ) -> list[_Learning]:
        self.relevant_calls.append(
            {
                "text": text,
                "agent_id": agent_id,
                "user_id": user_id,
                "team_id": team_id,
                "org_id": org_id,
            }
        )
        return self.relevant


def _identity(**overrides: Any) -> AgentIdentity:
    base: dict[str, Any] = {"name": "tester"}
    base.update(overrides)
    return AgentIdentity(**base)


@pytest.fixture
def builder() -> ContextBuilder:
    return ContextBuilder()


async def test_build_with_no_soul_no_learnings_returns_messages_unchanged(
    builder: ContextBuilder,
) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager()

    result_messages, kept_ids = await builder.build(messages, _identity(), prompt_manager=pm)

    assert result_messages == messages
    assert kept_ids == []


async def test_build_with_soul_prepends_system_message(builder: ContextBuilder) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager({"agent.tester.soul": "You are tester."})

    result_messages, _ = await builder.build(messages, _identity(), prompt_manager=pm)

    assert result_messages[0] == {"role": "system", "content": "You are tester."}
    assert result_messages[1] == messages[0]


async def test_build_uses_custom_soul_prompt_name(builder: ContextBuilder) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager({"custom.soul": "Custom soul."})

    result_messages, _ = await builder.build(
        messages, _identity(soul_prompt_name="custom.soul"), prompt_manager=pm
    )

    assert result_messages[0]["content"] == "Custom soul."


async def test_build_soul_exceeding_budget_logs_warning_and_continues(
    builder: ContextBuilder, caplog: pytest.LogCaptureFixture
) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager({"agent.tester.soul": "x" * 100})

    with caplog.at_level("WARNING"):
        result_messages, _ = await builder.build(
            messages, _identity(), prompt_manager=pm, system_token_budget=1
        )

    assert "exceeds token budget" in caplog.text
    assert result_messages[0]["content"] == "x" * 100


async def test_build_merges_into_existing_system_message(builder: ContextBuilder) -> None:
    messages = [
        {"role": "system", "content": "existing"},
        {"role": "user", "content": "hi"},
    ]
    pm = _FakePromptManager({"agent.tester.soul": "soul text"})

    result_messages, _ = await builder.build(messages, _identity(), prompt_manager=pm)

    assert result_messages[0] == {"role": "system", "content": "soul text\n\nexisting"}
    assert len(result_messages) == 2


async def test_build_promoted_learnings_included_when_enabled(builder: ContextBuilder) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager()
    store = _FakeLearningStore(promoted=[_Learning(learning="be nice", id=1, rca_category="tone")])

    result_messages, kept_ids = await builder.build(
        messages,
        _identity(memory_config={"learnings": True}),
        prompt_manager=pm,
        learning_store=store,
        org_id="org-1",
        team_id="team-1",
        user_id="user-1",
        agent_id="agent-1",
    )

    assert kept_ids == [1]
    content = result_messages[0]["content"]
    assert '<maistro:corrections type="promoted">' in content
    assert "[tone] be nice" in content
    assert store.promoted_calls == [
        {
            "org_id": "org-1",
            "team_id": "team-1",
            "user_id": "user-1",
            "agent_id": "agent-1",
        }
    ]


async def test_build_skips_promoted_learnings_when_memory_config_disabled(
    builder: ContextBuilder,
) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager()
    store = _FakeLearningStore(promoted=[_Learning(learning="be nice", id=1)])

    result_messages, kept_ids = await builder.build(
        messages, _identity(), prompt_manager=pm, learning_store=store
    )

    assert result_messages == messages
    assert kept_ids == []
    assert store.promoted_calls == []


async def test_build_matched_learnings_use_latest_user_message(builder: ContextBuilder) -> None:
    messages = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "second"},
    ]
    pm = _FakePromptManager()
    store = _FakeLearningStore(relevant=[_Learning(learning="matched fact", id=2)])

    result_messages, kept_ids = await builder.build(
        messages,
        _identity(memory_config={"learnings": True}),
        prompt_manager=pm,
        learning_store=store,
        agent_id="agent-1",
        user_id="user-1",
        team_id="team-1",
        org_id="org-1",
    )

    assert kept_ids == [2]
    assert store.relevant_calls == [
        {
            "text": "second",
            "agent_id": "agent-1",
            "user_id": "user-1",
            "team_id": "team-1",
            "org_id": "org-1",
        }
    ]
    content = result_messages[0]["content"]
    assert '<maistro:corrections type="matched">' in content
    assert "- matched fact" in content


async def test_build_no_matched_learnings_when_no_user_message(builder: ContextBuilder) -> None:
    messages = [{"role": "assistant", "content": "hi"}]
    pm = _FakePromptManager()
    store = _FakeLearningStore(relevant=[_Learning(learning="matched fact", id=2)])

    result_messages, kept_ids = await builder.build(
        messages,
        _identity(memory_config={"learnings": True}),
        prompt_manager=pm,
        learning_store=store,
    )

    assert result_messages == messages
    assert kept_ids == []
    assert store.relevant_calls == []


async def test_build_drops_learnings_exceeding_budget(builder: ContextBuilder) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager()
    store = _FakeLearningStore(
        promoted=[
            _Learning(learning="a" * 10, id=1),
            _Learning(learning="b" * 10, id=2),
        ]
    )

    result_messages, kept_ids = await builder.build(
        messages,
        _identity(memory_config={"learnings": True}),
        prompt_manager=pm,
        learning_store=store,
        system_token_budget=20,
    )

    assert kept_ids == [1]
    content = result_messages[0]["content"]
    assert "aaaaaaaaaa" in content
    assert "bbbbbbbbbb" not in content


async def test_build_learnings_none_fit_budget_renders_no_block(builder: ContextBuilder) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager()
    store = _FakeLearningStore(promoted=[_Learning(learning="a" * 100, id=1)])

    result_messages, kept_ids = await builder.build(
        messages,
        _identity(memory_config={"learnings": True}),
        prompt_manager=pm,
        learning_store=store,
        system_token_budget=10,
    )

    assert result_messages == messages
    assert kept_ids == []


async def test_build_no_learnings_at_all_skips_block(builder: ContextBuilder) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager()
    store = _FakeLearningStore(promoted=[])

    result_messages, kept_ids = await builder.build(
        messages,
        _identity(memory_config={"learnings": True}),
        prompt_manager=pm,
        learning_store=store,
    )

    assert result_messages == messages
    assert kept_ids == []


async def test_build_zero_remaining_budget_skips_matched_learnings(
    builder: ContextBuilder,
) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager({"agent.tester.soul": "x" * 40})
    store = _FakeLearningStore(relevant=[_Learning(learning="matched", id=3)])

    result_messages, kept_ids = await builder.build(
        messages,
        _identity(memory_config={"learnings": True}),
        prompt_manager=pm,
        learning_store=store,
        system_token_budget=10,
    )

    assert kept_ids == []
    assert store.relevant_calls == []
    assert result_messages[0]["content"] == "x" * 40


async def test_build_enable_cache_breakpoints_injects_blocks(builder: ContextBuilder) -> None:
    messages = [{"role": "user", "content": "hi"}]
    pm = _FakePromptManager({"agent.tester.soul": "soul text"})

    result_messages, _ = await builder.build(
        messages, _identity(), prompt_manager=pm, enable_cache_breakpoints=True
    )

    content = result_messages[0]["content"]
    assert isinstance(content, list)
    assert content[0]["cache_control"] == {"type": "ephemeral"}


def test_inject_cache_breakpoints_no_messages_returns_empty() -> None:
    assert inject_cache_breakpoints([]) == []


def test_inject_cache_breakpoints_no_system_message_returns_unchanged() -> None:
    messages = [{"role": "user", "content": "hi"}]
    assert inject_cache_breakpoints(messages) == messages


def test_inject_cache_breakpoints_splits_on_learnings_boundary() -> None:
    content = 'stable part\n\n<maistro:corrections type="promoted">stuff</maistro:corrections>'
    messages = [{"role": "system", "content": content}, {"role": "user", "content": "hi"}]

    result = inject_cache_breakpoints(messages)

    blocks = result[0]["content"]
    assert len(blocks) == 2
    assert blocks[0]["text"] == "stable part"
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert blocks[1]["text"].startswith("<maistro:corrections")
    assert "cache_control" not in blocks[1]


def test_inject_cache_breakpoints_no_boundary_marks_whole_text() -> None:
    messages = [{"role": "system", "content": "just soul text"}, {"role": "user", "content": "hi"}]

    result = inject_cache_breakpoints(messages)

    blocks = result[0]["content"]
    assert len(blocks) == 1
    assert blocks[0]["text"] == "just soul text"
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}


def test_inject_cache_breakpoints_boundary_at_start_marks_whole_text() -> None:
    content = '<maistro:corrections type="promoted">stuff</maistro:corrections>'
    messages = [{"role": "system", "content": content}, {"role": "user", "content": "hi"}]

    result = inject_cache_breakpoints(messages)

    blocks = result[0]["content"]
    assert len(blocks) == 1
    assert blocks[0]["text"] == content


def test_inject_cache_breakpoints_list_content_marks_first_block() -> None:
    messages = [
        {
            "role": "system",
            "content": [{"type": "text", "text": "part1"}, {"type": "text", "text": "part2"}],
        },
        {"role": "user", "content": "hi"},
    ]

    result = inject_cache_breakpoints(messages)

    blocks = result[0]["content"]
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in blocks[1]


def test_inject_cache_breakpoints_list_content_preserves_existing_cache_control() -> None:
    messages = [
        {
            "role": "system",
            "content": [
                {"type": "text", "text": "part1", "cache_control": {"type": "persistent"}},
            ],
        },
        {"role": "user", "content": "hi"},
    ]

    result = inject_cache_breakpoints(messages)

    blocks = result[0]["content"]
    assert blocks[0]["cache_control"] == {"type": "persistent"}


class TestContextBuilderMutationHardening:
    def test_constants_estimate_tokens_and_keyword_only_signatures(self) -> None:
        assert _DEFAULT_SYSTEM_TOKEN_BUDGET == 4096
        # Non-multiple of 4 proves floor division (//) vs float division (/) (L35).
        assert _estimate_tokens("x" * 5) == 1
        assert isinstance(_estimate_tokens("x" * 5), int)
        assert (
            inspect.signature(_render_learnings_block).parameters["block_type"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(ContextBuilder.build).parameters["prompt_manager"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(_append_memory_block).parameters["budget_chars"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(_apply_learnings).parameters["kind"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(_assemble_messages).parameters["enable_cache_breakpoints"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )

    def test_render_learnings_block_exact_budget_prefix_break_and_empty_count(self) -> None:
        # Exact overhead = len(header) + len(footer) + 2; each entry adds len(entry) + 1.
        header = '<maistro:corrections type="promoted">'
        footer = "</maistro:corrections>"
        # Entry 1: "- alpha" (len 7), Entry 2: "- beta" (len 6), Entry 3: "- c" (len 3).
        # With use_rca_prefix=False and raw_category present -> no prefix (kills L93 and->or).
        lr1 = _Learning(learning="alpha", id=1, rca_category="cat")
        lr2 = _Learning(learning="beta", id=2, rca_category="cat")
        lr3 = _Learning(learning="c", id=3, rca_category="cat")

        overhead = len(header) + len(footer) + 2
        e1 = len("- alpha") + 1
        e2 = len("- beta") + 1

        # Budget 1 char short of fitting lr1 -> returns (None, [], 0) (kills L83, L96, L104).
        assert _render_learnings_block(
            [lr1], block_type="promoted", budget_chars=overhead + e1 - 1, use_rca_prefix=False
        ) == (None, [], 0)

        # Budget exact for lr1 -> fits lr1, does NOT include [cat] prefix (kills L93, L96 `>` vs `>=`, +1 vs +2/+0).
        block1, ids1, added1 = _render_learnings_block(
            [lr1], block_type="promoted", budget_chars=overhead + e1, use_rca_prefix=False
        )
        assert block1 is not None and "[cat]" not in block1
        assert ids1 == [1] and added1 == 1

        # Budget fits lr1 + lr2 exactly; lr3 is shorter than lr2's overflow? Test break vs continue:
        # Put a long lr_big between lr1 and lr3 so break stops BEFORE lr3 while continue would add lr3!
        lr_big = _Learning(learning="x" * 20, id=99, rca_category="cat")
        # Budget = overhead + e1 + len("- c") + 1 (enough for lr1 + lr3, NOT enough for lr1 + lr_big).
        block_b, ids_b, added_b = _render_learnings_block(
            [lr1, lr_big, lr3],
            block_type="promoted",
            budget_chars=overhead + e1 + len("- c") + 1,
            use_rca_prefix=False,
        )
        assert ids_b == [1] and added_b == 1 and block_b is not None and "- c" not in block_b

        # Budget exact for lr1 + lr2 -> kills L99 `used += len(entry) + 1` (+2, +0, |, ^, /, //, *, **, <<, -).
        block2, ids2, added2 = _render_learnings_block(
            [lr1, lr2],
            block_type="promoted",
            budget_chars=overhead + e1 + e2,
            use_rca_prefix=False,
        )
        assert ids2 == [1, 2] and added2 == 2 and block2 is not None
        block2_tight, ids2_tight, added2_tight = _render_learnings_block(
            [lr1, lr2],
            block_type="promoted",
            budget_chars=overhead + e1 + e2 - 1,
            use_rca_prefix=False,
        )
        assert ids2_tight == [1] and added2_tight == 1 and block2_tight is not None

    @pytest.mark.asyncio
    async def test_memory_block_exact_budget_and_floor_div(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        seen_tokens: list[int] = []

        class _SpyPolicy:
            def __init__(self, payload: str) -> None:
                self._payload = payload

            async def assemble(self, **kwargs: Any) -> str:
                seen_tokens.append(kwargs["budget_tokens"])
                return self._payload

        async def _build_with(
            policy: _SpyPolicy, *, soul: str, budget_tokens: int
        ) -> list[dict[str, Any]]:
            built, _ids = await ContextBuilder().build(
                [{"role": "user", "content": "hi"}],
                _identity(),
                prompt_manager=_FakePromptManager({"agent.tester.soul": soul}),
                context_assembly_policy=policy,  # type: ignore[arg-type]
                system_token_budget=budget_tokens,
            )
            return built

        # Budget left after the soul <= 0 (4 - 4 == 0 and 4 - 5 == -1) -> the policy is never asked.
        await _build_with(_SpyPolicy("m"), soul="abcd", budget_tokens=1)
        await _build_with(_SpyPolicy("m"), soul="abcde", budget_tokens=1)
        assert seen_tokens == []

        # Budget left == 1 (tests <= 0 vs <= 1) -> the policy IS asked, with 1 // 4 == 0 tokens,
        # and an empty answer adds no block and spends nothing.
        one_left = await _build_with(_SpyPolicy(""), soul="abc", budget_tokens=1)
        assert seen_tokens == [0]
        assert "<maistro:memory>" not in str(one_left)
        parts: list[str] = []
        assert _append_memory_block("", budget_chars=1, system_parts=parts) == 1
        assert parts == []

        # Exact block length fit vs 1-char overflow + remaining budget math.
        payload = "hello"
        expected_block = f"<maistro:memory>\n{payload}\n</maistro:memory>"
        exact_len = len(expected_block)  # 39

        # 1 char short -> dropped (`>` vs `==`, `<`, `<=`, `is`, etc.)
        rem_short = _append_memory_block(payload, budget_chars=exact_len - 1, system_parts=parts)
        assert rem_short == exact_len - 1 and parts == []

        # Exact fit -> appended and remaining == 0 (`>` vs `>=`, `!=`, `is not`)
        rem_exact = _append_memory_block(payload, budget_chars=exact_len, system_parts=parts)
        assert rem_exact == 0 and parts == [expected_block]

        # Larger budget: remaining == 77 - 39 == 38 kills the `-` mutations.
        parts.clear()
        rem_big = _append_memory_block(payload, budget_chars=77, system_parts=parts)
        assert rem_big == 77 - exact_len

        # Floor division where build asks the policy: 80 - 3 == 77 chars left -> 77 // 4 == 19
        # tokens (a non-multiple of 4 tells // from /), and the block lands in the prompt.
        seen_tokens.clear()
        built = await _build_with(_SpyPolicy(payload), soul="abc", budget_tokens=20)
        assert seen_tokens == [19] and isinstance(seen_tokens[0], int)
        assert expected_block in str(built[0]["content"])

    def test_apply_learnings_dropped_debug_log_and_exact_count(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # 5 learnings, budget fits 2 -> dropped 3/5 (kills L283 `<` and ALL L286 `len - added` mutations!).
        learnings = [_Learning(learning=f"item{i}", id=i) for i in range(5)]
        header = '<maistro:corrections type="matched">'
        footer = "</maistro:corrections>"
        budget_for_two = len(header) + len(footer) + 2 + 2 * (len("- item0") + 1)
        parts: list[str] = []
        kept: list[int] = []
        with caplog.at_level(logging.DEBUG, logger="maistro.context_builder"):
            _apply_learnings(
                learnings,
                kind="matched",
                use_rca_prefix=False,
                budget_chars=budget_for_two,
                system_parts=parts,
                kept_ids=kept,
            )
        assert kept == [0, 1]
        assert any(
            isinstance(r.args, tuple) and r.args[:2] == (3, 5)
            for r in caplog.records
            if "dropped" in r.msg
        )

        # When all fit (added == len(learnings)), NO "dropped" debug message is emitted (kills L283 `<` vs `<=`/`==`).
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger="maistro.context_builder"):
            _apply_learnings(
                learnings[:2],
                kind="matched",
                use_rca_prefix=False,
                budget_chars=budget_for_two,
                system_parts=[],
                kept_ids=[],
            )
        assert not any("dropped" in r.msg for r in caplog.records)

    @pytest.mark.asyncio
    async def test_build_budget_boundaries_roles_and_cache_idx_one(
        self, builder: ContextBuilder, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Exact budget_chars == 0: soul == 40 chars, system_token_budget=10 -> NO warning (kills L139 `<` vs `<=`, `!=`, `< 1`)
        # AND learnings NOT queried (kills L147 `> 0` vs `>= 0`, `> -1`).
        store = _FakeLearningStore(
            promoted=[_Learning(learning="p", id=1, rca_category="rc")],
            relevant=[_Learning(learning="r", id=2, rca_category="rc")],
        )
        pm_exact = _FakePromptManager({"agent.tester.soul": "s" * 40})
        with caplog.at_level(logging.WARNING, logger="maistro.context_builder"):
            await builder.build(
                [{"role": "user", "content": "hi"}],
                _identity(memory_config={"learnings": True}),
                prompt_manager=pm_exact,
                learning_store=store,
                system_token_budget=10,
            )
        assert not any("exceeds token budget" in r.msg for r in caplog.records)
        assert store.promoted_calls == [] and store.relevant_calls == []

        # budget_chars == -1 (soul == 41 chars, budget=10 -> 40-41=-1): warning IS emitted (kills L139 `< -1`)
        # AND learnings NOT queried (kills L147 `>` vs `!=` and L173 `>` vs `!=`).
        caplog.clear()
        pm_over1 = _FakePromptManager({"agent.tester.soul": "s" * 41})
        with caplog.at_level(logging.WARNING, logger="maistro.context_builder"):
            await builder.build(
                [{"role": "user", "content": "hi"}],
                _identity(memory_config={"learnings": True}),
                prompt_manager=pm_over1,
                learning_store=store,
                system_token_budget=10,
            )
        assert any("exceeds token budget" in r.msg for r in caplog.records)
        assert store.promoted_calls == [] and store.relevant_calls == []

        # budget_chars == 1 (soul == 39 chars, budget=10 -> 40-39=1): BOTH promoted and relevant ARE queried (kills L147/L173 `> 1`).
        pm_rem1 = _FakePromptManager({"agent.tester.soul": "s" * 39})
        await builder.build(
            [
                {"role": "".join(["us", "er"]), "content": "real-user-query"},
                {"role": "zzz_role", "content": "not-a-user"},
            ],
            _identity(memory_config={"learnings": True}),
            prompt_manager=pm_rem1,
            learning_store=store,
            system_token_budget=10,
        )
        assert len(store.promoted_calls) == 1
        assert len(store.relevant_calls) == 1
        # Non-interned "user" found despite trailing "zzz_role" > "user" (kills L165 `==` vs `>=` and `is`).
        assert store.relevant_calls[0]["text"] == "real-user-query"

        # Matched learnings render WITHOUT rca prefix (kills L185 `use_rca_prefix=False -> True`).
        pm_room = _FakePromptManager({"agent.tester.soul": "soul"})
        msgs, _ = await builder.build(
            [{"role": "user", "content": "q"}],
            _identity(memory_config={"learnings": True}),
            prompt_manager=pm_room,
            learning_store=_FakeLearningStore(
                relevant=[_Learning(learning="matched-text", id=7, rca_category="secret_cat")]
            ),
            system_token_budget=100,
        )
        assert "[secret_cat]" not in msgs[0]["content"]
        assert "matched-text" in msgs[0]["content"]

        # _assemble_messages non-interned "system" merges, while role < "system" ("assistant") prepends (L305 `==` vs `is`/`<=`).
        merged = _assemble_messages(
            [{"role": "".join(["sys", "tem"]), "content": "existing"}],
            ["added"],
            enable_cache_breakpoints=False,
        )
        assert (
            len(merged) == 1
            and "added" in merged[0]["content"]
            and "existing" in merged[0]["content"]
        )
        prepended = _assemble_messages(
            [{"role": "assistant", "content": "hello"}],
            ["added"],
            enable_cache_breakpoints=False,
        )
        assert len(prepended) == 2 and prepended[0]["role"] == "system"

        # inject_cache_breakpoints: role < "system" ("assistant") returns unchanged (kills L321 `!=` vs `>`),
        # non-interned "system" IS processed (kills L321 `!=` vs `is not`),
        # and boundary at idx == 1 splits into 2 blocks (kills L329 `idx > 0` vs `idx > 1`).
        asst = [{"role": "assistant", "content": "hi"}]
        assert inject_cache_breakpoints(asst) == asst
        idx1 = [
            {
                "role": "".join(["sys", "tem"]),
                "content": 'X<maistro:corrections type="promoted">m</maistro:corrections>',
            }
        ]
        res_idx1 = inject_cache_breakpoints(idx1)
        assert isinstance(res_idx1[0]["content"], list) and len(res_idx1[0]["content"]) == 2
        assert res_idx1[0]["content"][0]["text"] == "X"

    @pytest.mark.asyncio
    async def test_final_five_context_builder_killables(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # L83: len(header) + len(footer) + 2 vs | and ^.
        # With block_type="abcdefghij", len(header)==40 (0b101000) and len(footer)+2==24 (0b11000),
        # so 40+24=64 while 40|24=56 and 40^24=48. With entry "- x" (len 3, +1=4), exact fit needs 68;
        # budget=67 must drop it (returns None), whereas | (60<=67) and ^ (52<=67) would keep it.
        lr = _Learning(learning="x", id=1)
        blk, ids, added = _render_learnings_block(
            [lr], block_type="abcdefghijk", budget_chars=67, use_rca_prefix=False
        )
        assert blk is None and ids == [] and added == 0

        # L139: budget_chars < 0 vs != 0 — positive remaining budget must NOT emit soul-exceeds warning.
        builder = ContextBuilder()
        pm = _FakePromptManager({"agent.tester.soul": "short"})
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="maistro.context_builder"):
            await builder.build(
                [{"role": "user", "content": "hi"}],
                _identity(),
                prompt_manager=pm,
                system_token_budget=100,
            )
        assert not any("exceeds token budget" in r.message for r in caplog.records)

        # budget_chars - len(block) vs budget_chars % len(block).
        parts: list[str] = []
        rem = _append_memory_block("mem", budget_chars=80, system_parts=parts)
        # block = "<maistro:memory>\nmem\n</maistro:memory>" (len 38): 80 - 38 == 42, while 80 % 38 == 4.
        assert rem == 80 - len(parts[0]) == 42

        # L283: added < len(learnings) vs is not — >256 learnings all fitting must NOT log dropped.
        many = [_Learning(learning="a", id=i) for i in range(260)]
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger="maistro.context_builder"):
            _apply_learnings(
                many,
                kind="promoted",
                use_rca_prefix=False,
                budget_chars=100_000,
                system_parts=[],
                kept_ids=[],
            )
        assert not any("Context budget: dropped" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_build_fetches_learnings_and_memory_concurrently_with_deterministic_order() -> None:
    """Promoted learnings, matched learnings, and episodic memory run concurrently
    via asyncio.gather while assembling strictly in soul -> promoted -> matched -> memory order.

    All three sources synchronize on a 3-party barrier: sequential execution
    would deadlock/timeout rather than pass.
    """
    arrived = 0
    all_arrived = asyncio.Event()

    async def _rendezvous() -> None:
        nonlocal arrived
        arrived += 1
        if arrived == 3:
            all_arrived.set()
        await asyncio.wait_for(all_arrived.wait(), timeout=2.0)

    class _ConcurrentLearningStore:
        async def get_promoted(self, **kwargs: Any) -> list[_Learning]:
            await _rendezvous()
            return [_Learning(learning="promoted rule", id=11, rca_category="ops")]

        async def find_relevant(self, text: str, **kwargs: Any) -> list[_Learning]:
            await _rendezvous()
            return [_Learning(learning="matched rule", id=22)]

    class _ConcurrentPolicy:
        async def assemble(self, **kwargs: Any) -> str:
            await _rendezvous()
            return "episodic fact"

    builder = ContextBuilder()
    pm = _FakePromptManager({"agent.tester.soul": "SOUL_HEADER"})
    messages, kept_ids = await builder.build(
        [{"role": "user", "content": "help me"}],
        _identity(memory_config={"learnings": True}),
        prompt_manager=pm,
        learning_store=_ConcurrentLearningStore(),  # type: ignore[arg-type]
        context_assembly_policy=_ConcurrentPolicy(),  # type: ignore[arg-type]
    )

    assert kept_ids == [11, 22]
    content = str(messages[0]["content"])
    assert content.index("SOUL_HEADER") < content.index("promoted rule")
    assert content.index("promoted rule") < content.index("matched rule")
    assert content.index("matched rule") < content.index("episodic fact")


_EPHEMERAL = {"type": "ephemeral"}


def test_assemble_places_dynamic_context_after_history_and_before_the_latest_user_turn() -> None:
    messages = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": "second"},
    ]

    result = _assemble_messages(messages, ["soul", "learnings"], enable_cache_breakpoints=False)

    # The soul and the earlier turns stay a stable prefix; what changes per
    # turn sits right before the turn it was assembled for.
    assert result == [
        {"role": "system", "content": "soul"},
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "answer"},
        {"role": "system", "content": "learnings"},
        {"role": "user", "content": "second"},
    ]


def test_assemble_drops_an_empty_incoming_system_message() -> None:
    result = _assemble_messages(
        [{"role": "system", "content": ""}, {"role": "user", "content": "hi"}],
        ["soul"],
        enable_cache_breakpoints=False,
    )

    assert result == [
        {"role": "system", "content": "soul"},
        {"role": "user", "content": "hi"},
    ]


def test_cache_breakpoints_leave_a_lone_message_untouched() -> None:
    lone = [{"role": "user", "content": "hi"}]

    assert _assemble_messages(lone, [], enable_cache_breakpoints=True) == lone


def test_cache_breakpoint_lands_on_the_last_turn_before_a_trailing_dynamic_block() -> None:
    # No user turn, so the dynamic block is the suffix and must stay uncached.
    result = _assemble_messages(
        [{"role": "assistant", "content": "earlier answer"}],
        ["soul", "learnings"],
        enable_cache_breakpoints=True,
    )

    assert result == [
        {
            "role": "system",
            "content": [{"type": "text", "text": "soul", "cache_control": _EPHEMERAL}],
        },
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "earlier answer", "cache_control": _EPHEMERAL}],
        },
        {"role": "system", "content": "learnings"},
    ]


def test_cache_breakpoint_on_block_content_marks_only_the_last_block() -> None:
    blocks = [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]

    result = _assemble_messages(
        [{"role": "user", "content": "q"}, {"role": "assistant", "content": blocks}],
        ["soul"],
        enable_cache_breakpoints=True,
    )

    assert result[-1]["content"] == [
        {"type": "text", "text": "a"},
        {"type": "text", "text": "b", "cache_control": _EPHEMERAL},
    ]
    # The caller's own message objects are copied, never edited in place.
    assert blocks == [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]


@pytest.mark.parametrize(
    "content",
    [
        # A breakpoint the caller already chose is kept exactly as written.
        [{"type": "text", "text": "a", "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
        # Nothing to mark: a tool-call turn carries no text, and an empty list no block.
        None,
        [],
    ],
)
def test_cache_breakpoint_leaves_marked_or_textless_content_as_it_was(content: Any) -> None:
    last = {"role": "assistant", "content": content}

    result = _assemble_messages(
        [{"role": "user", "content": "q"}, last],
        ["soul"],
        enable_cache_breakpoints=True,
    )

    assert result[-1] == {"role": "assistant", "content": content}


def test_cache_breakpoints_mark_only_the_stable_prefix_when_no_turn_follows_it() -> None:
    # Every message after the merged system prefix is itself a system note, so
    # there is no conversational turn to carry a second breakpoint.
    result = _assemble_messages(
        [{"role": "system", "content": "a"}, {"role": "system", "content": "b"}],
        ["soul"],
        enable_cache_breakpoints=True,
    )

    assert result == [
        {
            "role": "system",
            "content": [{"type": "text", "text": "soul\n\na", "cache_control": _EPHEMERAL}],
        },
        {"role": "system", "content": "b"},
    ]
