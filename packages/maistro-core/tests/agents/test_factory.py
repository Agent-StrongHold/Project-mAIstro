"""Tests for agent factory: filesystem seeding, manifest parsing, strategy construction."""

from __future__ import annotations

import inspect
import logging
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.exc import SQLAlchemyError

import maistro.agents.factory as factory_mod
from maistro.agents.factory import (
    _build_delegate_strategy,
    _build_identity_from_manifest,
    _build_persist_registry,
    _build_strategy,
    _builtin_agent_row,
    _instantiate,
    _load_agents_from_db,
    _load_preamble,
    _manifest_sub_agents,
    _parse_agent_dir,
    _persist_agent_record,
    _render_preamble,
    _safe_tuple,
    _seed_agent_directory,
    _strict_str_tuple,
    _upsert_agent_soul,
    _wire_agent_runtime_extensions,
    create_agents,
    instantiate_agent,
    register_strategy,
)
from maistro.agents.strategies.direct import DirectStrategy
from maistro.types.agent import AgentIdentity
from maistro.types.errors import ConfigError


class _RecordingPromptManager:
    def __init__(self) -> None:
        self.upserts: list[tuple[str, str]] = []

    async def upsert(self, name: str, body: str, label: str = "") -> None:
        self.upserts.append((name, body))


def _write_agent_dir(
    base: Path,
    name: str,
    *,
    manifest_extra: dict[str, Any] | None = None,
    soul: str = "Soul body.",
    rules: str | None = None,
    soul_file: str | None = None,
) -> Path:
    agent_dir = base / name
    agent_dir.mkdir()
    manifest = {"name": name}
    if manifest_extra:
        manifest.update(manifest_extra)
    import yaml

    (agent_dir / "agent.yaml").write_text(yaml.safe_dump(manifest))
    soul_filename = soul_file or "SOUL.md"
    (agent_dir / soul_filename).write_text(soul)
    if rules is not None:
        (agent_dir / "RULES.md").write_text(rules)
    return agent_dir


class TestLoadPreamble:
    def test_returns_contents_when_present(self, tmp_path: Path) -> None:
        (tmp_path / "PREAMBLE.md").write_text("hello {{agent_name}}")
        assert _load_preamble(tmp_path) == "hello {{agent_name}}"

    def test_missing_preamble_fails_closed(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError, match=r"PREAMBLE\.md"):
            _load_preamble(tmp_path)


class TestRenderPreamble:
    def test_substitutes_defaults(self) -> None:
        out = _render_preamble("{{agent_name}}: {{capabilities}}", {"name": "Scribe"})
        assert out.startswith("Scribe: You are a")

    def test_manifest_description_overrides_default(self) -> None:
        out = _render_preamble(
            "{{agent_description}}", {"name": "X", "description": "a custom desc"}
        )
        assert out == "a custom desc"

    def test_manifest_string_capabilities_override(self) -> None:
        out = _render_preamble("{{capabilities}}", {"name": "X", "capabilities": "  custom caps  "})
        assert out == "custom caps"

    def test_manifest_non_string_capabilities_ignored(self) -> None:
        out = _render_preamble("{{capabilities}}", {"name": "X", "capabilities": 123})
        assert "text-based AI assistant" in out

    def test_unknown_variable_renders_empty(self) -> None:
        assert _render_preamble("{{nonsense}}", {"name": "X"}) == ""


class TestParseAgentDir:
    def test_missing_manifest_returns_none(self, tmp_path: Path) -> None:
        agent_dir = tmp_path / "ghost"
        agent_dir.mkdir()
        assert _parse_agent_dir(agent_dir) is None

    def test_invalid_manifest_not_dict_returns_none_and_warns(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        agent_dir = tmp_path / "bad"
        agent_dir.mkdir()
        (agent_dir / "agent.yaml").write_text("- just\n- a\n- list\n")
        with caplog.at_level(logging.WARNING):
            assert _parse_agent_dir(agent_dir) is None
        assert "Invalid agent.yaml" in caplog.text

    def test_manifest_missing_name_returns_none(self, tmp_path: Path) -> None:
        agent_dir = tmp_path / "noname"
        agent_dir.mkdir()
        (agent_dir / "agent.yaml").write_text("description: x\n")
        assert _parse_agent_dir(agent_dir) is None

    def test_valid_manifest_with_soul_and_rules(self, tmp_path: Path) -> None:
        agent_dir = _write_agent_dir(tmp_path, "scribe", soul="My soul", rules="My rules")
        result = _parse_agent_dir(agent_dir)
        assert result is not None
        manifest, soul, rules = result
        assert manifest["name"] == "scribe"
        assert soul == "My soul"
        assert rules == "My rules"

    def test_missing_soul_file_returns_empty_string(self, tmp_path: Path) -> None:
        agent_dir = tmp_path / "nosoul"
        agent_dir.mkdir()
        import yaml

        (agent_dir / "agent.yaml").write_text(yaml.safe_dump({"name": "nosoul"}))
        result = _parse_agent_dir(agent_dir)
        assert result is not None
        _, soul, rules = result
        assert soul == ""
        assert rules == ""

    def test_custom_soul_filename(self, tmp_path: Path) -> None:
        agent_dir = _write_agent_dir(
            tmp_path,
            "custom",
            manifest_extra={"soul": "CUSTOM_SOUL.md"},
            soul="custom body",
            soul_file="CUSTOM_SOUL.md",
        )
        result = _parse_agent_dir(agent_dir)
        assert result is not None
        _, soul, _ = result
        assert soul == "custom body"


class TestSafeTuple:
    def test_none_returns_empty(self) -> None:
        assert _safe_tuple(None) == ()

    def test_empty_string_returns_empty(self) -> None:
        assert _safe_tuple("") == ()

    def test_non_empty_string_returns_single_tuple(self) -> None:
        assert _safe_tuple("solo") == ("solo",)

    def test_list_of_strings(self) -> None:
        assert _safe_tuple(["a", "b"]) == ("a", "b")

    def test_list_of_dicts_extracts_name(self) -> None:
        assert _safe_tuple([{"name": "a"}, {"name": "b"}]) == ("a", "b")

    def test_other_type_returns_empty(self) -> None:
        assert _safe_tuple(42) == ()


class TestStrictStrTuple:
    def test_none_returns_empty(self) -> None:
        assert _strict_str_tuple(None, field="tools", agent_name="x") == ()

    def test_string_wraps_in_tuple(self) -> None:
        assert _strict_str_tuple("solo", field="tools", agent_name="x") == ("solo",)

    def test_list_of_strings(self) -> None:
        assert _strict_str_tuple(["a", "b"], field="tools", agent_name="x") == ("a", "b")

    def test_non_list_non_string_raises(self) -> None:
        with pytest.raises(ConfigError, match="field 'tools' has type int"):
            _strict_str_tuple(42, field="tools", agent_name="x")

    def test_list_with_non_string_entries_raises(self) -> None:
        with pytest.raises(ConfigError, match="non-string entries"):
            _strict_str_tuple(["a", 1], field="tools", agent_name="x")


class TestBuildIdentityFromManifest:
    def test_defaults(self) -> None:
        identity = _build_identity_from_manifest({"name": "scribe"})
        assert identity.name == "scribe"
        assert identity.soul_prompt_name == "agent.scribe.soul"
        assert identity.trust_tier == "t2"
        assert identity.reasoning_strategy == "direct"
        assert identity.max_tool_rounds == 3

    def test_reasoning_overrides(self) -> None:
        manifest = {
            "name": "x",
            "reasoning": {"strategy": "react", "max_rounds": 5, "phases": ["plan", "act"]},
        }
        identity = _build_identity_from_manifest(manifest)
        assert identity.reasoning_strategy == "react"
        assert identity.max_tool_rounds == 5
        assert identity.phases == ("plan", "act")

    def test_max_subtasks_takes_priority_over_max_rounds(self) -> None:
        manifest = {"name": "x", "reasoning": {"max_subtasks": 7, "max_rounds": 5}}
        identity = _build_identity_from_manifest(manifest)
        assert identity.max_tool_rounds == 7

    def test_full_manifest_fields(self) -> None:
        manifest = {
            "name": "x",
            "version": "2.0.0",
            "description": "desc",
            "model": "claude",
            "model_fallbacks": ["gpt"],
            "model_constraints": {"max_tokens": 100},
            "tools": ["read_file"],
            "skills": ["search"],
            "rules": ["no-evil"],
            "sub_agents": ["helper"],
            "trust_tier": "t1",
            "priority_tier": "P0",
            "memory": {"learnings": True},
        }
        identity = _build_identity_from_manifest(manifest)
        assert identity.version == "2.0.0"
        assert identity.model == "claude"
        assert identity.model_fallbacks == ("gpt",)
        assert identity.tools == ("read_file",)
        assert identity.skills == ("search",)
        assert identity.rules == ("no-evil",)
        assert identity.sub_agents == ("helper",)
        assert identity.trust_tier == "t1"
        assert identity.priority_tier == "P0"
        assert identity.memory_config == {"learnings": True}


class TestBuildDelegateStrategy:
    def test_no_sub_agents_raises(self) -> None:
        identity = AgentIdentity(name="x", reasoning_strategy="delegate")
        with pytest.raises(ConfigError, match="non-empty 'sub_agents'"):
            _build_delegate_strategy(identity)

    def test_builds_routing_table_from_available_agents(self) -> None:
        identity = AgentIdentity(
            name="x",
            reasoning_strategy="delegate",
            sub_agents=("artificer", "scribe"),
        )
        strategy = _build_delegate_strategy(identity)
        assert strategy._routing.get("code") == "artificer"
        assert strategy._routing.get("creative") == "scribe"
        assert strategy._default == "artificer"

    def test_uses_default_agent_when_present(self) -> None:
        identity = AgentIdentity(
            name="x",
            reasoning_strategy="delegate",
            sub_agents=("artificer", "default"),
        )
        strategy = _build_delegate_strategy(identity)
        assert strategy._default == "default"


class TestBuildStrategy:
    def test_direct_strategy(self) -> None:
        identity = AgentIdentity(name="x", reasoning_strategy="direct")
        assert isinstance(_build_strategy(identity), DirectStrategy)

    def test_unknown_strategy_falls_back_to_direct(self, caplog: pytest.LogCaptureFixture) -> None:
        identity = AgentIdentity(name="x", reasoning_strategy="nonexistent")
        with caplog.at_level(logging.WARNING):
            strategy = _build_strategy(identity)
        assert isinstance(strategy, DirectStrategy)
        assert "Unknown strategy" in caplog.text

    def test_delegate_strategy_routed(self) -> None:
        identity = AgentIdentity(name="x", reasoning_strategy="delegate", sub_agents=("artificer",))
        strategy = _build_strategy(identity)
        assert strategy._default == "artificer"

    def test_registered_strategy_construction_error_wrapped(self) -> None:
        class _BadStrategy:
            def __init__(self) -> None:
                raise TypeError("boom")

        register_strategy("bad", _BadStrategy)
        identity = AgentIdentity(name="x", reasoning_strategy="bad")
        try:
            with pytest.raises(ConfigError, match="could not be constructed"):
                _build_strategy(identity)
        finally:
            factory_mod._STRATEGY_REGISTRY.pop("bad", None)


class TestRegisterCustomStrategies:
    def test_registers_known_strategies(self) -> None:
        factory_mod._register_custom_strategies()
        assert "react" in factory_mod._STRATEGY_REGISTRY
        assert "delegate" in factory_mod._STRATEGY_REGISTRY

    def test_import_error_is_swallowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import builtins

        real_import = builtins.__import__
        attempted = False

        def _fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
            nonlocal attempted
            if name == "maistro.agents.strategies.react":
                attempted = True
                raise ImportError("simulated")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _fake_import)
        factory_mod._register_custom_strategies()

        assert attempted is True

    @pytest.mark.parametrize(
        "module_name",
        [
            "maistro.agents.strategies.delegate",
            "maistro.agents.strategies.builders_learning",
            "maistro.agents.strategies.plan_execute",
            "maistro.agents.artificer.strategy",
        ],
    )
    def test_import_error_swallowed_for_each_strategy(
        self, module_name: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import builtins

        real_import = builtins.__import__
        attempted = False

        def _fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
            nonlocal attempted
            if name == module_name:
                attempted = True
                raise ImportError("simulated")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _fake_import)
        factory_mod._register_custom_strategies()

        assert attempted is True


class TestInstantiate:
    def _base_deps(self) -> dict[str, Any]:
        return {
            "llm": object(),
            "context_builder": object(),
            "prompt_manager": object(),
            "warden": object(),
        }

    def test_tool_executor_dropped_when_no_tools_declared(self) -> None:
        identity = AgentIdentity(name="x")
        agent = _instantiate(identity, tool_executor=lambda *_a: None, **self._base_deps())
        assert agent._tool_executor is None

    def test_tool_executor_kept_when_tools_declared(self) -> None:
        identity = AgentIdentity(name="x", tools=("read_file",))
        sentinel_executor = object()
        agent = _instantiate(identity, tool_executor=sentinel_executor, **self._base_deps())
        assert agent._tool_executor is sentinel_executor


class TestBuildPersistRegistry:
    def test_no_engine_returns_none(self) -> None:
        assert _build_persist_registry(None) is None

    def test_construction_failure_returns_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _raise(_engine: Any) -> Any:
            raise RuntimeError("boom")

        monkeypatch.setattr("maistro.persistence.pg_agents.PgAgentRegistry", _raise)
        assert _build_persist_registry(object()) is None

    def test_construction_success_returns_registry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sentinel = object()
        monkeypatch.setattr(
            "maistro.persistence.pg_agents.PgAgentRegistry", lambda _engine: sentinel
        )
        assert _build_persist_registry(object()) is sentinel


def _create_agents_kwargs(agents_dir: str | Path, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "agents_dir": agents_dir,
        "prompt_manager": _RecordingPromptManager(),
        "llm": None,
        "context_builder": None,
        "warden": None,
        "sentinel": None,
        "learning_store": None,
        "learning_extractor": None,
        "outcome_store": None,
        "session_store": None,
        "quota_tracker": None,
        "tracer": None,
    }
    base.update(overrides)
    return base


class TestCreateAgentsFilesystem:
    @pytest.fixture(autouse=True)
    def _preamble(self, tmp_path: Path) -> None:
        # The factory fails closed without a versioned preamble (#840), so every
        # filesystem-seeding scenario needs one on disk.
        (tmp_path / "PREAMBLE.md").write_text("# Shared preamble for {{agent_name}}")

    async def test_missing_agents_dir_returns_empty_and_warns(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        kwargs = _create_agents_kwargs(tmp_path / "nope")
        with caplog.at_level(logging.WARNING):
            agents = await create_agents(**kwargs)
        assert agents == {}
        assert "not found" in caplog.text

    async def test_seeds_agents_from_directory(self, tmp_path: Path) -> None:
        _write_agent_dir(tmp_path, "scribe", soul="Scribe soul")
        _write_agent_dir(tmp_path, "ranger", soul="Ranger soul")
        prompt_manager = _RecordingPromptManager()
        kwargs = _create_agents_kwargs(tmp_path, prompt_manager=prompt_manager)

        agents = await create_agents(**kwargs)

        assert set(agents) == {"scribe", "ranger"}
        seeded_names = {name for name, _ in prompt_manager.upserts}
        assert "agent.scribe.soul" in seeded_names
        assert "agent.ranger.soul" in seeded_names

    async def test_non_directory_entries_skipped(self, tmp_path: Path) -> None:
        _write_agent_dir(tmp_path, "scribe")
        (tmp_path / "loose_file.txt").write_text("ignore me")
        kwargs = _create_agents_kwargs(tmp_path)

        agents = await create_agents(**kwargs)

        assert set(agents) == {"scribe"}

    async def test_dirs_without_manifest_skipped(self, tmp_path: Path) -> None:
        _write_agent_dir(tmp_path, "scribe")
        (tmp_path / "empty_dir").mkdir()
        kwargs = _create_agents_kwargs(tmp_path)

        agents = await create_agents(**kwargs)

        assert set(agents) == {"scribe"}

    async def test_no_agents_found_warns(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        kwargs = _create_agents_kwargs(tmp_path)
        with caplog.at_level(logging.WARNING):
            agents = await create_agents(**kwargs)
        assert agents == {}
        assert "No agents loaded" in caplog.text

    async def test_resolver_can_see_earlier_agents(self, tmp_path: Path) -> None:
        _write_agent_dir(tmp_path, "alpha")
        _write_agent_dir(tmp_path, "beta")
        kwargs = _create_agents_kwargs(tmp_path)

        agents = await create_agents(**kwargs)

        assert agents["alpha"]._agent_resolver("alpha") is agents["alpha"]
        assert agents["beta"]._agent_resolver("alpha") is agents["alpha"]

    async def test_roster_allow_lists_reach_the_container_delegator(self, tmp_path: Path) -> None:
        """The production roster must make the wired in-process path admissible."""
        from maistro.a2a.delegate import A2ADelegator, DelegationMode
        from maistro.runs.task_kinds import DIRECT_SUBMISSION_AGENT

        _write_agent_dir(
            tmp_path,
            "planner",
            manifest_extra={"delegation": {"sub_agents": ["researcher"]}},
        )
        _write_agent_dir(tmp_path, "researcher")
        delegator = A2ADelegator()

        await create_agents(**_create_agents_kwargs(tmp_path, a2a_delegator=delegator))

        task_id = delegator.delegate_task(
            "planner",
            "research X",
            "researcher",
            delegation_mode=DelegationMode.ALLOW_LIST,
        )
        assert delegator.get_task_status(task_id) is not None

        # Direct task/chat admissions use a reserved system principal rather
        # than an empty ``from_agent``; the same roster bounds its targets.
        direct_task_id = delegator.delegate_task(
            DIRECT_SUBMISSION_AGENT,
            "research X",
            "researcher",
            delegation_mode=DelegationMode.ALLOW_LIST,
        )
        assert delegator.get_task_status(direct_task_id) is not None

    async def test_goal_pursuit_delegation_is_bounded_by_the_loaded_roster(
        self, tmp_path: Path
    ) -> None:
        from maistro.a2a.delegate import A2ADelegator, DelegationMode
        from maistro.goals.reconciliation import GOAL_RECONCILIATION_AGENT

        _write_agent_dir(tmp_path, "researcher")
        delegator = A2ADelegator()
        await create_agents(**_create_agents_kwargs(tmp_path, a2a_delegator=delegator))

        def delegate(target: str) -> str:
            return delegator.delegate_task(
                GOAL_RECONCILIATION_AGENT, "pursue goal", target, DelegationMode.ALLOW_LIST
            )

        receipt = delegator.get_task_status(delegate("researcher"))
        assert receipt is not None and receipt.to_agent == "researcher"
        with pytest.raises(ValueError, match="cannot delegate to"):
            delegate("not-in-roster")

    async def test_roster_agent_cannot_take_the_goal_pursuit_sender(self, tmp_path: Path) -> None:
        from maistro.a2a.delegate import A2ADelegator
        from maistro.goals.reconciliation import GOAL_RECONCILIATION_AGENT

        _write_agent_dir(tmp_path, GOAL_RECONCILIATION_AGENT)
        with pytest.raises(ConfigError, match="reserved delegation principal"):
            await create_agents(**_create_agents_kwargs(tmp_path, a2a_delegator=A2ADelegator()))

    async def test_delegator_without_registration_surface_is_refused(self, tmp_path: Path) -> None:
        """A configured delegator that cannot accept capabilities is refused loudly.

        Reaching the factory with a delegator whose ``register_agent_capability``
        is not callable is a composition fault, not an empty roster: the
        roster's allow-lists would silently never project into the receipt
        service, and every in-process delegation would be refused downstream.
        """
        _write_agent_dir(tmp_path, "planner")

        class _OpaqueDelegator:
            register_agent_capability = None  # present but not callable

        with pytest.raises(ConfigError, match="cannot register agent capabilities"):
            await create_agents(**_create_agents_kwargs(tmp_path, a2a_delegator=_OpaqueDelegator()))

    async def test_empty_roster_registers_no_direct_submission_principal(
        self, tmp_path: Path
    ) -> None:
        """The reserved direct-submission principal is bounded by the loaded roster.

        With no agents loaded there is nothing to bound the principal to, so it
        must stay unregistered: a direct admission naming any target remains a
        real refusal instead of an implicit allow-everything.
        """
        from maistro.a2a.delegate import A2ADelegator, DelegationMode
        from maistro.runs.task_kinds import DIRECT_SUBMISSION_AGENT

        delegator = A2ADelegator()
        agents = await create_agents(**_create_agents_kwargs(tmp_path, a2a_delegator=delegator))
        assert agents == {}

        with pytest.raises(ValueError, match="no delegation capabilities"):
            delegator.delegate_task(
                DIRECT_SUBMISSION_AGENT,
                "research X",
                "planner",
                delegation_mode=DelegationMode.ALLOW_LIST,
            )

    async def test_persist_registry_invoked_when_engine_present(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_agent_dir(tmp_path, "scribe")
        persisted: list[str] = []

        class _FakePersistRegistry:
            async def upsert(self, record: Any) -> None:
                persisted.append(record.name)

        monkeypatch.setattr(
            factory_mod, "_build_persist_registry", lambda _engine: _FakePersistRegistry()
        )

        async def _fake_persist_agent_record(
            persist_registry: Any, identity: Any, full_soul: str, rules: Any
        ) -> None:
            await persist_registry.upsert(identity)

        monkeypatch.setattr(factory_mod, "_persist_agent_record", _fake_persist_agent_record)

        kwargs = _create_agents_kwargs(tmp_path, sa_engine=object())
        await create_agents(**kwargs)

        assert persisted == ["scribe"]

    async def test_db_engine_present_but_empty_falls_back_to_filesystem(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_agent_dir(tmp_path, "scribe")

        class _EmptyRegistry:
            def __init__(self, _engine: object) -> None:
                pass

            async def count(self) -> int:
                return 0

            # Neither this fake nor `_BrokenRegistry` below had an `upsert`
            # until #297. They did not need one: `_persist_agent_record` raised
            # `ModuleNotFoundError` on its import before it could call it, so an
            # incomplete double was indistinguishable from a complete one.
            async def upsert(self, record: dict[str, Any]) -> None:
                return None

        monkeypatch.setattr("maistro.persistence.pg_agents.PgAgentRegistry", _EmptyRegistry)
        kwargs = _create_agents_kwargs(tmp_path, sa_engine=object())

        agents = await create_agents(**kwargs)

        assert set(agents) == {"scribe"}

    async def test_db_load_failure_falls_back_to_filesystem(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_agent_dir(tmp_path, "scribe")

        class _BrokenRegistry:
            def __init__(self, _engine: object) -> None:
                pass

            async def count(self) -> int:
                raise RuntimeError("db down")

            async def upsert(self, record: dict[str, Any]) -> None:
                return None

        monkeypatch.setattr("maistro.persistence.pg_agents.PgAgentRegistry", _BrokenRegistry)
        kwargs = _create_agents_kwargs(tmp_path, sa_engine=object())

        agents = await create_agents(**kwargs)

        assert set(agents) == {"scribe"}


class TestPersistAgentRecord:
    """The write-back that never happened (#297).

    What used to be here is worth recording, because it is why this went
    unnoticed for as long as it did. `test_success_path_builds_record_and_upserts`
    **injected `maistro.models` and `maistro.models.agent` into `sys.modules`**
    with a fake `AgentRecord`, so the "success path" it exercised was one that
    could not occur: the module does not exist in this repository, and `maistro`
    is a regular package, so nothing outside `maistro-core` can contribute it.
    The test manufactured the missing module rather than noticing it was missing.

    Its neighbour asserted the failure was swallowed and logged, which was true
    and was the whole defect: an unconditional failure logged as if it were an
    occasional one.
    """

    async def test_the_row_reaches_the_registry(self) -> None:
        upserted: list[dict[str, Any]] = []

        class _Registry:
            async def upsert(self, record: dict[str, Any]) -> None:
                upserted.append(record)

        identity = AgentIdentity(
            name="x",
            tools=("read_file",),
            skills=("search",),
            model_fallbacks=("gpt",),
        )
        await factory_mod._persist_agent_record(_Registry(), identity, "full soul text", "rules")

        assert len(upserted) == 1
        row = upserted[0]
        assert row["name"] == "x"
        assert row["soul"] == "full soul text"
        assert row["rules"] == "rules"
        assert row["tools"] == ["read_file"]
        assert row["provenance"] == "builtin"

    async def test_a_database_error_is_tolerated_and_named(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The agents still load from the filesystem; only the write-back is
        lost. The message says which of those two happened, rather than reusing
        one line for a transient outage and a permanent defect."""

        class _Down:
            async def upsert(self, record: dict[str, Any]) -> None:
                raise SQLAlchemyError("connection refused")

        identity = AgentIdentity(name="x")
        with caplog.at_level(logging.WARNING):
            await factory_mod._persist_agent_record(_Down(), identity, "soul", "")
        assert "was not written back to the registry" in caplog.text

    async def test_a_defect_in_the_row_is_raised_not_logged(self) -> None:
        """The direction that matters. `except Exception` is what let a
        permanent `ModuleNotFoundError` present as a database problem for the
        life of the function; anything that is not the database is a defect in
        this module and has to be loud."""

        class _Registry:
            async def upsert(self, record: dict[str, Any]) -> None:
                raise TypeError("row has a field the registry does not write")

        with pytest.raises(TypeError):
            await factory_mod._persist_agent_record(_Registry(), AgentIdentity(name="x"), "s", "")

    async def test_a_missing_upsert_is_raised_too(self) -> None:
        """A registry double without the method is a defect in the test, not a
        database outage. Both `_EmptyRegistry` and `_BrokenRegistry` above were
        exactly this until #297, and nothing said so."""
        with pytest.raises(AttributeError):
            await factory_mod._persist_agent_record(object(), AgentIdentity(name="x"), "s", "")


class TestTheBuiltinRow:
    """`_builtin_agent_row` is what the registry receives. The two fields the
    dead `AgentRecord(...)` call passed that are not columns are the record of
    why this is asserted rather than assumed."""

    def test_it_carries_no_org_id(self) -> None:
        """`agents` declares no such column. Not a prohibition on org scope --
        that is a soft axis maistro-core does carry (root decision 7, ADR-068,
        #386) -- and `org_id=""` was not a scope value in any case."""
        row = factory_mod._builtin_agent_row(AgentIdentity(name="x"), "soul", "rules")
        assert "org_id" not in row

    def test_it_carries_no_preamble_flag(self) -> None:
        """`preamble=True` was passed to a table with no such column. The
        rendered preamble is part of `soul`, which is where it belongs."""
        row = factory_mod._builtin_agent_row(AgentIdentity(name="x"), "PREAMBLE\nsoul", "rules")
        assert "preamble" not in row
        assert row["soul"] == "PREAMBLE\nsoul"

    def test_the_soul_is_the_rendered_text_not_the_identity_s(self) -> None:
        """`AgentIdentity` has no soul text -- it names a prompt. Passing the
        identity alone would persist an empty soul."""
        row = factory_mod._builtin_agent_row(AgentIdentity(name="x"), "rendered", "rules")
        assert row["soul"] == "rendered"


class TestGovernedLlmClientComposition:
    def test_explicit_library_client_is_preserved_without_governed_composition(self) -> None:
        from maistro.agents.factory import _governed_llm_client

        llm = object()
        assert _governed_llm_client(llm, None) is llm

    def test_admitted_calls_compose_a_governed_client(self) -> None:
        from maistro.agents.factory import _governed_llm_client
        from maistro.capabilities.model_chat import GovernedLLMClient

        calls = object()
        client = _governed_llm_client(object(), calls)
        assert isinstance(client, GovernedLLMClient)
        assert client._calls is calls

    def test_matching_governed_client_is_shared_without_reconstruction(self) -> None:
        from maistro.agents.factory import _governed_llm_client
        from maistro.capabilities.model_chat import GovernedLLMClient

        calls = object()
        client = GovernedLLMClient(calls)
        assert _governed_llm_client(client, calls) is client

    def test_conflicting_governed_authorities_refuse_composition(self) -> None:
        from maistro.agents.factory import _governed_llm_client
        from maistro.capabilities.model_chat import GovernedLLMClient

        with pytest.raises(ConfigError, match="different admitted model calls"):
            _governed_llm_client(GovernedLLMClient(object()), object())


class TestCreateAgentsGovernedPath:
    async def test_configured_admitted_calls_wrap_every_agent(self, tmp_path: Path) -> None:
        """An explicit admitted-call authority replaces the bare injected client."""
        from maistro.capabilities.model_chat import GovernedLLMClient

        (tmp_path / "PREAMBLE.md").write_text("# Shared preamble for {{agent_name}}")
        _write_agent_dir(tmp_path, "scribe")
        calls = object()
        kwargs = _create_agents_kwargs(tmp_path, llm=object(), admitted_calls=calls)

        agents = await create_agents(**kwargs)

        assert isinstance(agents["scribe"]._llm, GovernedLLMClient)
        assert agents["scribe"]._llm._calls is calls


class TestCreateAgentsAuditWiring:
    """#847: the canonical audit trail reaches every constructed Agent."""

    @pytest.fixture(autouse=True)
    def _preamble(self, tmp_path: Path) -> None:
        (tmp_path / "PREAMBLE.md").write_text("# Shared preamble for {{agent_name}}")

    async def test_audit_log_passed_to_every_agent(self, tmp_path: Path) -> None:
        from maistro.security.sentinel.audit import InMemoryAuditLog

        _write_agent_dir(tmp_path, "scribe", soul="Scribe soul")
        audit_log = InMemoryAuditLog()
        kwargs = _create_agents_kwargs(tmp_path, audit_log=audit_log)

        agents = await create_agents(**kwargs)

        assert set(agents) == {"scribe"}
        assert all(agent._audit_log is audit_log for agent in agents.values())

    async def test_audit_log_defaults_to_none(self, tmp_path: Path) -> None:
        _write_agent_dir(tmp_path, "scribe", soul="Scribe soul")
        kwargs = _create_agents_kwargs(tmp_path)

        agents = await create_agents(**kwargs)

        assert set(agents) == {"scribe"}
        assert all(agent._audit_log is None for agent in agents.values())


async def _assert_factory_db_and_seed_contracts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sync_pm_cls: type[Any],
    info_logs: list[tuple[object, ...]],
) -> None:
    # L403 _build_persist_registry logs line 374 on constructor error
    warn_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    monkeypatch.setattr(
        factory_mod.logger, "warning", lambda *a, **kw: warn_calls.append((a, dict(kw)))
    )

    class _BoomReg:
        def __init__(self, _engine: object) -> None:
            raise RuntimeError("no db")

    monkeypatch.setattr("maistro.persistence.pg_agents.PgAgentRegistry", _BoomReg)
    assert _build_persist_registry(object()) is None
    assert warn_calls and warn_calls[-1][0][2] == 374

    # L421/L426/L433/L437 _load_agents_from_db: count 0 / -1 / 1 / exception with exc_info=True
    ident_db = _build_identity_from_manifest({"name": "db-agent"})

    def _make_reg_cls(cnt: int, *, fail: bool = False):
        class _FakeReg:
            def __init__(self, _engine: object) -> None:
                pass

            async def count(self) -> int:
                if fail:
                    raise RuntimeError("db down")
                return cnt

            async def list_active(self) -> list[Any]:
                return [ident_db]

            async def souls(self) -> dict[str, str]:
                return {"db-agent": "soul text"}

        return _FakeReg

    base_deps = {
        k: v
        for k, v in _create_agents_kwargs(tmp_path).items()
        if k
        in {
            "llm",
            "context_builder",
            "prompt_manager",
            "warden",
            "sentinel",
            "learning_store",
            "learning_extractor",
            "outcome_store",
            "session_store",
            "quota_tracker",
            "tracer",
        }
    }
    monkeypatch.setattr("maistro.persistence.pg_agents.PgAgentRegistry", _make_reg_cls(0))
    assert await _load_agents_from_db(object(), sync_pm_cls(None), base_deps) is None
    monkeypatch.setattr("maistro.persistence.pg_agents.PgAgentRegistry", _make_reg_cls(-1))
    assert await _load_agents_from_db(object(), sync_pm_cls(None), base_deps) is None
    monkeypatch.setattr("maistro.persistence.pg_agents.PgAgentRegistry", _make_reg_cls(1))
    loaded = await _load_agents_from_db(object(), sync_pm_cls(None), base_deps)
    assert loaded is not None and list(loaded) == ["db-agent"]
    assert loaded["db-agent"]._llm is base_deps["llm"]
    warn_calls.clear()
    monkeypatch.setattr(
        "maistro.persistence.pg_agents.PgAgentRegistry", _make_reg_cls(1, fail=True)
    )
    assert await _load_agents_from_db(object(), sync_pm_cls(None), base_deps) is None
    assert warn_calls and warn_calls[-1][1].get("exc_info") is True

    # L483 _builtin_agent_row active is True
    assert _builtin_agent_row(ident_db, "s", "r")["active"] is True

    # L513 _persist_agent_record logs warning with exc_info=True on SQLAlchemyError
    class _FailUpsert:
        async def upsert(self, _row: dict[str, Any]) -> None:
            raise SQLAlchemyError("upsert denied")

    warn_calls.clear()
    await _persist_agent_record(_FailUpsert(), ident_db, "s", "r")
    assert warn_calls and warn_calls[-1][1].get("exc_info") is True

    # L559 _seed_agent_directory logs db=False when persist_registry is None and db=True when set
    (tmp_path / "PREAMBLE.md").write_text("# Preamble {{agent_name}}")
    _write_agent_dir(tmp_path, "seed-a")
    info_logs.clear()
    await _seed_agent_directory(
        tmp_path / "seed-a",
        preamble="# Preamble {{agent_name}}",
        prompt_manager=sync_pm_cls(None),
        persist_registry=None,
        deps=base_deps,
        agents={},
    )
    assert info_logs[-1][-1] is False

    class _OkUpsert:
        async def upsert(self, _row: dict[str, Any]) -> None:
            pass

    info_logs.clear()
    await _seed_agent_directory(
        tmp_path / "seed-a",
        preamble="# Preamble {{agent_name}}",
        prompt_manager=sync_pm_cls(None),
        persist_registry=_OkUpsert(),
        deps=base_deps,
        agents={},
    )
    assert info_logs[-1][-1] is True

    # L664 create_agents skips _load_agents_from_db when sa_engine is None and uses it when truthy
    monkeypatch.setattr("maistro.persistence.pg_agents.PgAgentRegistry", _make_reg_cls(1))
    from_db = await create_agents(**_create_agents_kwargs(tmp_path, sa_engine=object()))
    assert set(from_db) == {"db-agent"}
    from_fs = await create_agents(**_create_agents_kwargs(tmp_path, sa_engine=None))
    assert set(from_fs) == {"seed-a"}


async def test_factory_mutation_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # L52/L182/L204/L341/L375/L519/L708 keyword-only seams
    for fn, param in (
        (_upsert_agent_soul, "label"),
        (_strict_str_tuple, "field"),
        (_manifest_sub_agents, "agent_name"),
        (_instantiate, "agent_resolver"),
        (instantiate_agent, "agent_resolver"),
        (_seed_agent_directory, "preamble"),
        (_wire_agent_runtime_extensions, "llm"),
    ):
        assert inspect.signature(fn).parameters[param].kind is inspect.Parameter.KEYWORD_ONLY

    # L66/L68/L70/L77/L78 _upsert_agent_soul: sync & async get, None/"", == non-interned, < and > diffs + exact +adds -removes
    info_logs: list[tuple[object, ...]] = []
    monkeypatch.setattr(factory_mod.logger, "info", lambda *a, **kw: info_logs.append(a))

    class _SyncPM:
        def __init__(self, current: object) -> None:
            self._current = current
            self.upserted: list[tuple[str, str, str]] = []

        def get(self, name: str, *, label: str = "production") -> object:
            return self._current

        async def upsert(self, name: str, content: str, *, label: str = "production") -> None:
            self.upserted.append((name, content, label))

    class _AsyncPM(_SyncPM):
        async def get(self, name: str, *, label: str = "production") -> object:
            return self._current

    assert await _upsert_agent_soul(_SyncPM(None), "a", "new") is None
    assert await _upsert_agent_soul(_SyncPM(""), "a", "new") is None
    assert await _upsert_agent_soul(_SyncPM("same"), "a", "".join(["sa", "me"])) is None
    info_logs.clear()
    diff1 = await _upsert_agent_soul(_SyncPM("aaa\nbbb\n"), "a", "aaa\nzzz\nccc\n")
    assert diff1 is not None and info_logs[-1][2] == 2 and info_logs[-1][3] == 1
    info_logs.clear()
    diff2 = await _upsert_agent_soul(_AsyncPM("zzz\n"), "a", "aaa\n")
    assert diff2 is not None and info_logs[-1][2] == 1 and info_logs[-1][3] == 1

    # L225 _manifest_sub_agents: equal non-interned, nested < flat, nested > flat
    assert _manifest_sub_agents(
        {"delegation": {"sub_agents": ["".join(["sub", "1"])]}, "sub_agents": ["sub1"]},
        agent_name="a",
    ) == ("sub1",)
    with pytest.raises(ConfigError, match="conflicts"):
        _manifest_sub_agents(
            {"delegation": {"sub_agents": ["a"]}, "sub_agents": ["z"]}, agent_name="a"
        )
    with pytest.raises(ConfigError, match="conflicts"):
        _manifest_sub_agents(
            {"delegation": {"sub_agents": ["z"]}, "sub_agents": ["a"]}, agent_name="a"
        )

    # L244 model_constraints preserved when non-empty
    ident_mc = _build_identity_from_manifest(
        {"name": "mc-agent", "model_constraints": {"max_cost": 1}}
    )
    assert ident_mc.model_constraints == {"max_cost": 1}

    # L287 _build_strategy non-interned "delegate"
    ident_del = _build_identity_from_manifest(
        {
            "name": "del-agent",
            "reasoning": {"strategy": "".join(["dele", "gate"])},
            "sub_agents": ["s1"],
        }
    )
    assert _build_strategy(ident_del).__class__.__name__ == "DelegateStrategy"
    await _assert_factory_db_and_seed_contracts(tmp_path, monkeypatch, _SyncPM, info_logs)
