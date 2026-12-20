"""Tests for conductor agent — top-level orchestrator for engineering tasks."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Iterator
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from pydantic import ValidationError

from maistro.agents import conductor as conductor_mod
from maistro.agents.circuit_breaker import (
    CircuitOpenError,
    CircuitState,
    DomainCircuitBank,
    llm_circuits,
    resolve_failure_domain,
)
from maistro.agents.conductor import (
    _RETRYABLE_STATUS_CODES,
    ConductorCall,
    _admit_call,
    _admitted_fallback_call,
    _call_gateway,
    _derived_identity,
    _get_tier_config,
    _governed_completion,
    _is_retryable,
    _parse_json_output,
    _run_with_retry,
    build_conductor,
    run_task,
)
from maistro.agents.types import ConductorOutput, LLMProviderError
from maistro.capabilities.effect_context import (
    binding_scope_policy,
    configure_default_effect_context,
    default_effect_context,
    new_effect_context,
    release_default_effect_context,
)
from maistro.capabilities.invocation import InvocationStatus
from maistro.capabilities.model_chat import model_execution_context
from maistro.config.models import DEFAULT_TIERS, Tier
from maistro.http import set_test_transport
from maistro.providers.errors import ModelNotFoundError
from maistro.providers.types import ModelMetadata
from maistro.quota.tracker import InMemoryQuotaTracker
from maistro.quota.usage_log import InMemoryUsageLog
from maistro.tasks.models import TaskCreate


@pytest.fixture(autouse=True)
def _dry_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run all conductor tests in dry-run mode unless explicitly disabled."""
    monkeypatch.setenv("MAISTRO_DRY_RUN", "1")


@pytest.fixture(autouse=True)
def _reset_circuit() -> None:
    llm_circuits.reset()


def _patched_client(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    transport = httpx.MockTransport(handler)
    set_test_transport(transport)


class TestConductorDryRun:
    async def test_returns_structured_output(self) -> None:
        task = TaskCreate(description="Add hello world endpoint")
        result = await run_task(task)
        assert result.success is True
        assert result.plan is not None
        assert len(result.plan.subtasks) > 0
        assert "DRY RUN" in result.final_answer

    async def test_respects_workspace(self) -> None:
        task = TaskCreate(
            description="Fix bug",
            workspace="/repos/test-repo",
        )
        result = await run_task(task)
        assert result.success is True

    async def test_handles_constraints(self) -> None:
        task = TaskCreate(
            description="Implement auth",
            constraints=["Use bcrypt", "Add tests"],
        )
        result = await run_task(task)
        assert result.success is True


class TestGetTierConfig:
    def test_known_tier_returns_matching_config(self) -> None:
        config = _get_tier_config(Tier.THOROUGH.value)
        assert config.tier == Tier.THOROUGH

    def test_none_tier_defaults_to_standard(self) -> None:
        config = _get_tier_config(None)
        assert config.tier == Tier.STANDARD

    def test_unknown_tier_value_defaults_to_standard(self) -> None:
        config = _get_tier_config(999)
        assert config.tier == Tier.STANDARD

    def test_zero_tier_defaults_to_standard(self) -> None:
        config = _get_tier_config(0)
        assert config.tier == Tier.STANDARD


class TestBuildConductor:
    def test_uses_master_key_when_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LITELLM_MASTER_KEY", "secret")
        call = build_conductor(model="openai:gpt-4", base_url="http://gw")
        assert call.api_key == "secret"
        assert call.model == "gpt-4"
        assert call.base_url == "http://gw"

    def test_falls_back_to_ollama_key_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LITELLM_MASTER_KEY", raising=False)
        call = build_conductor()
        assert call.api_key == "ollama"

    def test_defaults_model_when_none(self) -> None:
        call = build_conductor()
        assert call.model == "maistro-default"

    def test_system_prompt_includes_json_schema(self) -> None:
        call = build_conductor()
        assert "MUST respond with valid JSON" in call.system_prompt


class TestCallGateway:
    @pytest.mark.asyncio
    async def test_raises_when_base_url_missing(self) -> None:
        call = ConductorCall(model="m", base_url=None, api_key="k", system_prompt="sys")
        with pytest.raises(LLMProviderError, match="no gateway base_url configured"):
            await _call_gateway(call, "hi", max_tokens=100, timeout=10)

    @pytest.mark.asyncio
    async def test_governed_egress_returns_content_without_legacy_http(
        self,
    ) -> None:
        captured: dict[str, Any] = {}

        class _Egress:
            async def complete(self, **kwargs: Any) -> Any:
                captured.update(kwargs)
                return type("Result", (), {"body": {"choices": [{"message": {"content": "{}"}}]}})()

        call = ConductorCall(model="m", base_url=None, api_key="", system_prompt="sys")
        result = await _call_gateway(
            call,
            "do thing",
            max_tokens=512,
            timeout=10,
            governed_egress=_Egress(),  # type: ignore[arg-type]
            invocation_identity=("run", "node", "attempt"),
            invocation_number=2,
        )

        assert result == "{}"
        assert captured["run_id"] == "run"
        assert captured["effect_key"] == "conductor-llm-2"

    @pytest.mark.asyncio
    async def test_posts_and_returns_content(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["headers"] = dict(request.headers)
            captured["body"] = json.loads(request.read())
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"success": true}'}}]},
            )

        _patched_client(monkeypatch, handler)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        result = await _call_gateway(call, "do thing", max_tokens=512, timeout=10)
        assert result == '{"success": true}'
        assert captured["url"] == "http://gw/chat/completions"
        assert captured["headers"]["authorization"] == "Bearer key"  # type: ignore[index]
        body = captured["body"]
        assert body["model"] == "m"  # type: ignore[index]
        assert body["max_tokens"] == 512  # type: ignore[index]
        assert body["response_format"] == {"type": "json_object"}  # type: ignore[index]

    @pytest.mark.asyncio
    async def test_raises_on_error_status(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500)

        _patched_client(monkeypatch, handler)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        with pytest.raises(httpx.HTTPStatusError):
            await _call_gateway(call, "do thing", max_tokens=512, timeout=10)

    @pytest.mark.asyncio
    async def test_on_response_hook_receives_body_and_response(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"x-ratelimit-remaining-requests": "10"},
                json={
                    "choices": [{"message": {"content": '{"success": true}'}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 7},
                },
            )

        _patched_client(monkeypatch, handler)
        captured: dict[str, object] = {}

        def on_response(data: dict, response: httpx.Response) -> None:
            captured["data"] = data
            captured["headers"] = dict(response.headers)

        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        result = await _call_gateway(
            call, "do thing", max_tokens=512, timeout=10, on_response=on_response
        )
        assert result == '{"success": true}'
        assert captured["data"]["usage"] == {"prompt_tokens": 5, "completion_tokens": 7}  # type: ignore[index]
        assert captured["headers"]["x-ratelimit-remaining-requests"] == "10"  # type: ignore[index]

    @pytest.mark.asyncio
    async def test_on_response_hook_failure_is_swallowed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"success": true}'}}]}
            )

        def broken_hook(data: dict, response: httpx.Response) -> None:
            raise RuntimeError("recording hook blew up")

        _patched_client(monkeypatch, handler)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        result = await _call_gateway(
            call, "do thing", max_tokens=512, timeout=10, on_response=broken_hook
        )
        assert result == '{"success": true}'


@pytest.fixture
def fallback_ledger(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[InMemoryUsageLog, InMemoryQuotaTracker]]:
    """A canonical effect context the conductor's governed fallback composes
    over, with its own usage log and quota ledger (#718).

    The fallback builds its client from the process default effect context,
    so the test publishes an isolated one rather than mutating the process
    singleton. The credential the fallback registers rides the same context,
    so the call acquires the caller's own gateway secret and lands on this
    ledger — never invisible, and never a fabricated identity.
    """
    log = InMemoryUsageLog()
    tracker = InMemoryQuotaTracker()
    effects = new_effect_context(
        policy_evaluator=binding_scope_policy,
        quota_tracker=tracker,
        usage_log=log,
    )
    configure_default_effect_context(effects)
    try:
        yield log, tracker
    finally:
        release_default_effect_context(effects)


class TestGovernedFallbackLedger:
    """#718: a caller that holds no egress still crosses the canonical
    Invocation. The fallback composes a governed client from the call's own
    endpoint, so the call is admitted, recorded, and reconciled here — never
    a raw HTTP call with a fabricated identity, and never invisible usage."""

    @pytest.mark.asyncio
    async def test_reported_usage_is_recorded_on_the_canonical_ledger(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fallback_ledger: tuple[InMemoryUsageLog, InMemoryQuotaTracker],
    ) -> None:
        log, tracker = fallback_ledger

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"success": true}'}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 7},
                },
            )

        _patched_client(monkeypatch, handler)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        with model_execution_context(
            run_id="run-fallback",
            node_run_id="node-fallback",
            attempt_id="attempt-fallback",
            correlation_id="corr-fallback",
            effect_key="fallback:call",
        ):
            result = await _call_gateway(call, "do thing", max_tokens=512, timeout=10)

        assert result == '{"success": true}'

        (event,) = log.events_for("m")
        assert event.input_tokens == 5
        assert event.output_tokens == 7
        assert event.provider == "m"
        assert event.usage_reported is True
        assert event.invocation_id is not None  # the real identity, not invented

        invocation = await default_effect_context().invocation_store.get(event.invocation_id)
        assert invocation is not None
        assert invocation.status is InvocationStatus.COMPLETED
        assert invocation.usage is not None
        assert invocation.usage.input_units == 5
        assert invocation.usage.output_units == 7
        assert invocation.run_id == "run-fallback"
        assert invocation.node_run_id == "node-fallback"

        (row,) = await tracker.get_all_usage()
        assert row["provider"] == "m"
        assert row["input_tokens"] == 5
        assert row["output_tokens"] == 7
        assert row["total_tokens"] == 12
        assert row["request_count"] == 1
        assert "usage_complete" not in row  # reported evidence, complete

    @pytest.mark.asyncio
    async def test_missing_usage_is_an_unreported_marker_not_a_zero(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fallback_ledger: tuple[InMemoryUsageLog, InMemoryQuotaTracker],
    ) -> None:
        log, tracker = fallback_ledger

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"success": true}'}}]}
            )

        _patched_client(monkeypatch, handler)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        await _call_gateway(call, "do thing", max_tokens=512, timeout=10)

        (event,) = log.events_for("m")
        assert event.input_tokens == 0
        assert event.output_tokens == 0
        assert event.usage_reported is False

        invocation = await default_effect_context().invocation_store.get(event.invocation_id)
        assert invocation is not None
        assert invocation.usage is None

        (row,) = await tracker.get_all_usage()
        assert row["provider"] == "m"
        assert row["total_tokens"] == 0
        assert row["unreported_count"] == 1
        assert row["usage_complete"] is False
        assert await tracker.get_usage_pct("m", "monthly", 100) is None

    @pytest.mark.asyncio
    async def test_governed_egress_leaves_no_fallback_ledger_entry(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fallback_ledger: tuple[InMemoryUsageLog, InMemoryQuotaTracker],
    ) -> None:
        """The canonical path owns the ledger; the fallback must not compose a
        second governed client when an egress was supplied."""
        log, _ = fallback_ledger

        class _Egress:
            async def complete(self, **kwargs: Any) -> Any:
                return type("Result", (), {"body": {"choices": [{"message": {"content": "{}"}}]}})()

        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        await _call_gateway(
            call,
            "do thing",
            max_tokens=512,
            timeout=10,
            governed_egress=_Egress(),  # type: ignore[arg-type]
        )

        assert log.events_for("m") == ()

    @pytest.mark.asyncio
    async def test_run_task_fallback_records_usage_evidence(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fallback_ledger: tuple[InMemoryUsageLog, InMemoryQuotaTracker],
    ) -> None:
        """The ordinary entry point (``run_task`` without an egress) is the
        call class the governed fallback exists for."""
        monkeypatch.setenv("MAISTRO_DRY_RUN", "0")
        log, _ = fallback_ledger

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": '{"success": true, "final_answer": "ok"}'}}
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 4},
                },
            )

        _patched_client(monkeypatch, handler)
        with (
            patch(
                "maistro.agents.conductor.resolve_model",
                return_value=("m", "http://gw", False),
            ),
            model_execution_context(
                run_id="run-task",
                node_run_id="node-task",
                attempt_id="attempt-task",
            ),
        ):
            task = TaskCreate(description="Implement feature")
            result = await run_task(task)

        assert result.success is True
        (event,) = log.events_for("m")
        assert event.input_tokens == 3
        assert event.output_tokens == 4
        assert event.usage_reported is True
        invocation = await default_effect_context().invocation_store.get(event.invocation_id)
        assert invocation is not None
        assert invocation.usage is not None
        assert invocation.run_id == "run-task"

    @pytest.mark.asyncio
    async def test_fallback_identity_is_derived_not_fabricated(
        self,
        monkeypatch: pytest.MonkeyPatch,
        fallback_ledger: tuple[InMemoryUsageLog, InMemoryQuotaTracker],
    ) -> None:
        """A caller that holds no execution context gets a unique,
        correlation-scoped identity — never the fabricated placeholder tuples
        the raw path used, and never an empty run_id."""
        log, _ = fallback_ledger

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json={"choices": [{"message": {"content": '{"success": true}'}}]}
            )

        _patched_client(monkeypatch, handler)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        with model_execution_context(correlation_id="corr-only"):
            await _call_gateway(call, "do thing", max_tokens=512, timeout=10)

        (event,) = log.events_for("m")
        invocation = await default_effect_context().invocation_store.get(event.invocation_id)
        assert invocation is not None
        assert invocation.run_id == "corr-only"
        assert invocation.node_run_id
        assert invocation.attempt_id


class TestIsRetryable:
    def test_timeout_error_is_retryable(self) -> None:
        assert _is_retryable(TimeoutError()) is True

    def test_connect_error_is_retryable(self) -> None:
        assert _is_retryable(httpx.ConnectError("boom")) is True

    def test_connect_timeout_is_retryable(self) -> None:
        # ConnectTimeout is not a TimeoutError subclass in httpx 0.28.x;
        # mirror llm_gateway.py, which treats both as an unreachable gateway.
        assert _is_retryable(httpx.ConnectTimeout("timed out")) is True

    def test_retryable_status_code_is_retryable(self) -> None:
        request = httpx.Request("GET", "http://x")
        response = httpx.Response(503, request=request)
        exc = httpx.HTTPStatusError("err", request=request, response=response)
        assert _is_retryable(exc) is True

    def test_non_retryable_status_code_is_not_retryable(self) -> None:
        request = httpx.Request("GET", "http://x")
        response = httpx.Response(400, request=request)
        exc = httpx.HTTPStatusError("err", request=request, response=response)
        assert _is_retryable(exc) is False

    def test_json_decode_error_is_retryable(self) -> None:
        try:
            json.loads("not json")
        except json.JSONDecodeError as exc:
            assert _is_retryable(exc) is True

    def test_validation_error_is_retryable(self) -> None:
        try:
            ConductorOutput.model_validate({"plan": "not-a-dict-of-plan-output"})
        except ValidationError as exc:
            assert _is_retryable(exc) is True

    def test_key_error_is_retryable(self) -> None:
        assert _is_retryable(KeyError("missing")) is True

    def test_other_exception_is_not_retryable(self) -> None:
        assert _is_retryable(ValueError("nope")) is False


class TestParseJsonOutput:
    def test_parses_valid_json(self) -> None:
        result = _parse_json_output('{"success": true, "final_answer": "done"}')
        assert result.success is True
        assert result.final_answer == "done"

    def test_raises_on_invalid_json(self) -> None:
        with pytest.raises(json.JSONDecodeError):
            _parse_json_output("not json")


class TestRunWithRetry:
    @pytest.mark.asyncio
    async def test_raises_when_circuit_open(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(llm_circuits, "admit", lambda _domain: False)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        tier_config = DEFAULT_TIERS[Tier.STANDARD]
        with pytest.raises(CircuitOpenError):
            await _run_with_retry(call, "prompt", tier_config, max_tokens=100)

    @pytest.mark.asyncio
    async def test_success_on_first_attempt(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"success": true}'}}]},
            )

        _patched_client(monkeypatch, handler)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        tier_config = DEFAULT_TIERS[Tier.STANDARD]
        result = await _run_with_retry(call, "prompt", tier_config, max_tokens=100)
        assert result.success is True

    @pytest.mark.asyncio
    async def test_retries_on_retryable_error_then_succeeds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        attempts = {"count": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            attempts["count"] += 1
            if attempts["count"] == 1:
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"success": true}'}}]},
            )

        _patched_client(monkeypatch, handler)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 3})
        result = await _run_with_retry(call, "prompt", tier_config, max_tokens=100)
        assert result.success is True
        assert attempts["count"] == 2

    @pytest.mark.asyncio
    async def test_raises_llm_provider_error_after_exhausting_retries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503)

        _patched_client(monkeypatch, handler)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 2})
        with pytest.raises(LLMProviderError, match="failed after 2 retries"):
            await _run_with_retry(call, "prompt", tier_config, max_tokens=100)

    @pytest.mark.asyncio
    async def test_raises_immediately_on_non_retryable_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(400)

        _patched_client(monkeypatch, handler)
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        tier_config = DEFAULT_TIERS[Tier.STANDARD]
        with pytest.raises(httpx.HTTPStatusError):
            await _run_with_retry(call, "prompt", tier_config, max_tokens=100)

    @pytest.mark.asyncio
    async def test_timeout_error_is_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def _timeout_call_gateway(*_args: object, **_kwargs: object) -> str:
            raise TimeoutError("too slow")

        monkeypatch.setattr("maistro.agents.conductor._call_gateway", _timeout_call_gateway)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        call = ConductorCall(model="m", base_url="http://gw", api_key="key", system_prompt="sys")
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 2})
        with pytest.raises(LLMProviderError):
            await _run_with_retry(call, "prompt", tier_config, max_tokens=100)


class TestRunScopedCircuits:
    """#1203: breaker scope follows the call's failure domain, not one flag."""

    @staticmethod
    def _call(model: str, base_url: str = "http://gw") -> ConductorCall:
        return ConductorCall(model=model, base_url=base_url, api_key="key", system_prompt="sys")

    @pytest.mark.asyncio
    async def test_failing_provider_does_not_block_healthy_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.read())
            if body["model"] == "flaky-model":
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"success": true}'}}]},
            )

        _patched_client(monkeypatch, handler)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 3})

        flaky = self._call("flaky-model")
        with pytest.raises(LLMProviderError):
            await _run_with_retry(flaky, "p", tier_config, max_tokens=100)
        with pytest.raises(LLMProviderError):
            await _run_with_retry(flaky, "p", tier_config, max_tokens=100)

        # Two exhausted calls x 3 attempts = 6 failures: the flaky domain is open.
        flaky_domain = resolve_failure_domain("flaky-model", "http://gw")
        assert llm_circuits.breaker(flaky_domain).state is CircuitState.OPEN

        # The healthy provider on the same gateway still admits and succeeds.
        healthy = self._call("healthy-model")
        result = await _run_with_retry(healthy, "p", tier_config, max_tokens=100)
        assert result.success is True
        healthy_domain = resolve_failure_domain("healthy-model", "http://gw")
        assert llm_circuits.breaker(healthy_domain).state is CircuitState.CLOSED

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "exc",
        [
            httpx.ConnectError("connection refused"),
            httpx.ConnectTimeout("connect timed out"),
        ],
    )
    async def test_shared_gateway_failure_blocks_every_provider_behind_it(
        self, monkeypatch: pytest.MonkeyPatch, exc: Exception
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise exc

        _patched_client(monkeypatch, handler)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 3})

        for model in ("model-a", "model-b"):
            with pytest.raises(LLMProviderError):
                await _run_with_retry(self._call(model), "p", tier_config, max_tokens=100)

        # ConnectError/ConnectTimeout are explicit shared-dependency
        # failures: the gateway-level breaker represents them for both
        # providers.
        for model in ("model-a", "model-b"):
            with pytest.raises(CircuitOpenError):
                await _run_with_retry(self._call(model), "p", tier_config, max_tokens=100)
        # ...while the provider-level breakers stayed closed (not their fault).
        gw_domain = resolve_failure_domain("model-a", "http://gw")
        assert llm_circuits.breaker(gw_domain).state is CircuitState.CLOSED

    @pytest.mark.asyncio
    async def test_router_fallback_selects_healthy_alternative(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        requested: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.read())
            requested.append(body["model"])
            if body["model"] == "flaky-model":
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"success": true}'}}]},
            )

        _patched_client(monkeypatch, handler)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 3})

        flaky = self._call("flaky-model")
        with pytest.raises(LLMProviderError):
            await _run_with_retry(flaky, "p", tier_config, max_tokens=100)
        with pytest.raises(LLMProviderError):
            await _run_with_retry(flaky, "p", tier_config, max_tokens=100)

        class _Router:
            """Registry-declared chain: flaky-model falls back to healthy-model."""

            async def fallback_chain(self, name: str) -> list[ModelMetadata]:
                assert name == "flaky-model"
                return [
                    ModelMetadata(
                        name="flaky-model",
                        provider="flaky-inc",
                        cost_per_1k_input=0,
                        cost_per_1k_output=0,
                        latency_p50_ms=1,
                    ),
                    ModelMetadata(
                        name="healthy-model",
                        provider="healthy-inc",
                        cost_per_1k_input=0,
                        cost_per_1k_output=0,
                        latency_p50_ms=2,
                    ),
                ]

        result = await _run_with_retry(flaky, "p", tier_config, max_tokens=100, router=_Router())
        assert result.success is True
        assert requested[-1] == "healthy-model"

    @pytest.mark.asyncio
    async def test_blocked_domain_without_router_raises_circuit_open(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503)

        _patched_client(monkeypatch, handler)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 3})
        call = self._call("flaky-model")
        for _ in range(2):
            with pytest.raises(LLMProviderError):
                await _run_with_retry(call, "p", tier_config, max_tokens=100)
        with pytest.raises(CircuitOpenError, match="flaky-model"):
            await _run_with_retry(call, "p", tier_config, max_tokens=100)

    @pytest.mark.asyncio
    async def test_router_unknown_model_fails_closed_naming_the_blocked_domain(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A router that cannot resolve the model is not a fallback path.

        The registry raising ModelNotFoundError must degrade to the same
        fail-fast CircuitOpenError as having no router at all — never to an
        unhandled error, and never to silently widening the call.
        """

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503)

        _patched_client(monkeypatch, handler)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 3})

        class _UnknownModelRouter:
            async def fallback_chain(self, name: str) -> list[ModelMetadata]:
                raise ModelNotFoundError(name)

        call = self._call("flaky-model")
        for _ in range(2):
            with pytest.raises(LLMProviderError):
                await _run_with_retry(call, "p", tier_config, max_tokens=100)
        with pytest.raises(CircuitOpenError, match="provider=flaky-model"):
            await _run_with_retry(
                call, "p", tier_config, max_tokens=100, router=_UnknownModelRouter()
            )

    @pytest.mark.asyncio
    async def test_fallback_chain_exhaustion_fails_closed_on_primary_domain(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every fallback candidate blocked: the call fails fast naming the
        requested domain rather than retrying into a known-open breaker."""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503)

        _patched_client(monkeypatch, handler)
        monkeypatch.setattr("maistro.agents.conductor.asyncio.sleep", lambda _delay: _noop())
        tier_config = DEFAULT_TIERS[Tier.STANDARD].model_copy(update={"max_llm_retries": 3})

        for model in ("flaky-model", "sibling-model"):
            with pytest.raises(LLMProviderError):
                await _run_with_retry(self._call(model), "p", tier_config, max_tokens=100)
            with pytest.raises(LLMProviderError):
                await _run_with_retry(self._call(model), "p", tier_config, max_tokens=100)

        class _ExhaustedRouter:
            """Registry chain: flaky-model -> sibling-model, itself blocked."""

            async def fallback_chain(self, name: str) -> list[ModelMetadata]:
                assert name == "flaky-model"
                return [
                    ModelMetadata(
                        name="sibling-model",
                        provider="sibling-model",
                        cost_per_1k_input=0,
                        cost_per_1k_output=0,
                        latency_p50_ms=1,
                    )
                ]

        with pytest.raises(CircuitOpenError, match="provider=flaky-model"):
            await _run_with_retry(
                self._call("flaky-model"),
                "p",
                tier_config,
                max_tokens=100,
                router=_ExhaustedRouter(),
            )

    @pytest.mark.asyncio
    async def test_domain_recovering_during_fallback_resolution_proceeds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The admission re-check absorbs the recovery race (#1203).

        The domain was open when admission started, and recovered (crossed
        its recovery timeout, entering HALF_OPEN) while the fallback chain
        was resolving and admitted no candidate. The re-check must lease the
        recovery probe and proceed on the ORIGINAL call — the fallback chain
        is a detour, not a rerouting mandate.
        """
        bank = DomainCircuitBank(failure_threshold=1, recovery_timeout=0.05)
        call = self._call("flaky-model")
        domain = resolve_failure_domain(model=call.model, base_url=call.base_url)
        bank.record_failure(domain)  # opens the provider breaker
        assert not bank.admit(domain)

        class _SlowEmptyRouter:
            async def fallback_chain(self, name: str) -> list[ModelMetadata]:
                await asyncio.sleep(0.1)  # recovery timeout elapses meanwhile
                return []  # no candidate admits: _admitted_fallback_call -> None

        admitted, admitted_domain = await _admit_call(call, bank, _SlowEmptyRouter())
        assert admitted is call
        assert admitted_domain.key() == domain.key()
        # The probe lease was taken by this caller, per-domain.
        assert bank.breaker(domain).state is CircuitState.HALF_OPEN


async def _noop() -> None:
    return None


class TestRunTaskLive:
    async def test_calls_gateway_when_not_dry_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MAISTRO_DRY_RUN", "0")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"success": true, "final_answer": "ok"}'}}]
                },
            )

        _patched_client(monkeypatch, handler)
        with patch(
            "maistro.agents.conductor.resolve_model",
            return_value=("m", "http://gw", False),
        ):
            task = TaskCreate(description="Implement feature")
            result = await run_task(task)
        assert result.success is True
        assert result.final_answer == "ok"

    async def test_no_constraints_uses_none_placeholder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MAISTRO_DRY_RUN", "0")
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = json.loads(request.read())
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '{"success": true}'}}]},
            )

        _patched_client(monkeypatch, handler)
        with patch(
            "maistro.agents.conductor.resolve_model",
            return_value=("m", "http://gw", False),
        ):
            task = TaskCreate(description="Implement feature")
            await run_task(task)
        body = captured["body"]
        user_msg = body["messages"][1]["content"]  # type: ignore[index]
        assert "Constraints:\nNone" in user_msg

    async def test_forwards_on_response_hook_to_gateway(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MAISTRO_DRY_RUN", "0")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"success": true}'}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                },
            )

        _patched_client(monkeypatch, handler)
        captured: dict[str, object] = {}

        def on_response(data: dict, response: httpx.Response) -> None:
            captured["data"] = data

        with patch(
            "maistro.agents.conductor.resolve_model",
            return_value=("m", "http://gw", False),
        ):
            task = TaskCreate(description="Implement feature")
            result = await run_task(task, on_response=on_response)
        assert result.success is True
        assert captured["data"]["usage"] == {"prompt_tokens": 1, "completion_tokens": 2}  # type: ignore[index]


class TestGovernedIdentityDerivation:
    """A governed completion without an explicit tuple consumes the ambient
    canonical identity the Attempt executor bound — never a fixed stand-in
    and never an all-blank tuple (#1084)."""

    async def test_identity_is_derived_from_the_bound_execution_context(self) -> None:
        from types import SimpleNamespace

        from maistro.agents.conductor import ConductorCall, _governed_completion
        from maistro.observability.correlation import bind_execution_context

        call = ConductorCall(model="m", base_url="http://gw", api_key="k", system_prompt="s")
        captured: dict[str, object] = {}

        class _Egress:
            async def complete(self, **kwargs: object) -> SimpleNamespace:
                captured.update(kwargs)
                return SimpleNamespace(
                    body={"model": "m", "choices": [{"message": {"content": "ok"}}]}
                )

        with bind_execution_context(
            run_id="run-persisted",
            node_run_id="node-persisted",
            attempt_id="attempt-persisted",
        ):
            content = await _governed_completion(
                call,
                "user prompt",
                128,
                _Egress(),  # type: ignore[arg-type]
                None,
                1,
                "ws-1",
                "project-1",
            )

        assert content == "ok"
        assert captured["run_id"] == "run-persisted"
        assert captured["node_run_id"] == "node-persisted"
        assert captured["attempt_id"] == "attempt-persisted"
        # The effect key stays the conductor's deterministic per-invocation
        # identity, so an Attempt retry addresses its own Invocation.
        assert captured["effect_key"] == "conductor-llm-1"

    async def test_no_ambient_context_still_yields_a_unique_recorded_identity(self) -> None:
        from types import SimpleNamespace

        from maistro.agents.conductor import ConductorCall, _governed_completion
        from maistro.observability.correlation import detached_execution_context

        call = ConductorCall(model="m", base_url="http://gw", api_key="k", system_prompt="s")
        captured: dict[str, object] = {}

        class _Egress:
            async def complete(self, **kwargs: object) -> SimpleNamespace:
                captured.update(kwargs)
                return SimpleNamespace(
                    body={"model": "m", "choices": [{"message": {"content": "ok"}}]}
                )

        with detached_execution_context():
            await _governed_completion(
                call,
                "user prompt",
                128,
                _Egress(),  # type: ignore[arg-type]
                None,
                1,
                "ws-1",
                "project-1",
            )

        # Never empty: an all-blank tuple would be the run_id:null best-effort
        # path the owner decision forbids.
        assert captured["run_id"]
        assert captured["node_run_id"]
        assert captured["attempt_id"]
        assert captured["run_id"] != captured["node_run_id"]


class TestGovernedCompletionGuards:
    """The governed gateway path must fail loudly on unusable bodies (#718).

    A governed completion is the canonical Invocation's physical call; a
    200 whose body carries no choices (or no message content) is provider
    breakage, not an empty answer -- returning "" would terminalize the
    Invocation as a successful zero-content call and record usage evidence
    for a response the conductor never received.
    """

    async def test_no_choices_is_a_provider_error(self) -> None:
        from types import SimpleNamespace

        from maistro.agents.conductor import ConductorCall, _governed_completion

        call = ConductorCall(model="m", base_url="http://gw", api_key="k", system_prompt="s")

        class _Egress:
            async def complete(self, **kwargs: object) -> SimpleNamespace:
                return SimpleNamespace(body={"model": "m", "choices": []})

        with pytest.raises(LLMProviderError, match="no choices"):
            await _governed_completion(
                call,
                "user prompt",
                128,
                _Egress(),  # type: ignore[arg-type]
                ("run-1", "node-1", "attempt-1"),
                1,
                "ws-1",
                "project-1",
            )

    async def test_no_content_is_a_provider_error(self) -> None:
        from types import SimpleNamespace

        from maistro.agents.conductor import ConductorCall, _governed_completion

        call = ConductorCall(model="m", base_url="http://gw", api_key="k", system_prompt="s")

        class _Egress:
            async def complete(self, **kwargs: object) -> SimpleNamespace:
                return SimpleNamespace(body={"model": "m", "choices": [{"message": {}}]})

        with pytest.raises(LLMProviderError, match="no content"):
            await _governed_completion(
                call,
                "user prompt",
                128,
                _Egress(),  # type: ignore[arg-type]
                ("run-1", "node-1", "attempt-1"),
                1,
                "ws-1",
                "project-1",
            )


async def _assert_conductor_run_task_logging(
    rec_awarn: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # run_task non-dry-run logs base_url or "default" and json_mode=True (L559, L560)
    info_logs: list[tuple[str, dict[str, Any]]] = []

    async def _rec_ainfo(event: str, **kw: Any) -> None:
        info_logs.append((event, kw))

    monkeypatch.setattr(
        conductor_mod,
        "logger",
        SimpleNamespace(awarning=rec_awarn, ainfo=_rec_ainfo),
    )
    monkeypatch.setattr(
        conductor_mod,
        "get_settings",
        lambda: SimpleNamespace(maistro_dry_run=False, max_tokens_per_task=100),
    )

    async def _fake_retry(*_a: Any, **_kw: Any) -> ConductorOutput:
        return ConductorOutput(final_answer="done", success=True)

    monkeypatch.setattr(conductor_mod, "_run_with_retry", _fake_retry)
    task = TaskCreate(description="do work", workspace="/tmp")

    monkeypatch.setattr(conductor_mod, "resolve_model", lambda _m: ("m1", None, False))
    await run_task(task)
    call_logs = [kw for _ev, kw in info_logs if "base_url" in kw]
    assert call_logs[-1]["base_url"] == "default"
    assert call_logs[-1]["json_mode"] is True

    monkeypatch.setattr(conductor_mod, "resolve_model", lambda _m: ("m1", "http://gw", False))
    await run_task(task)
    call_logs2 = [kw for _ev, kw in info_logs if "base_url" in kw]
    assert call_logs2[-1]["base_url"] == "http://gw"


async def _assert_conductor_retry_and_run_task(
    call: ConductorCall,
    hook_warns: list[tuple[str, dict[str, Any]]],
    rec_awarn: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # _admitted_fallback_call skips non-interned self model and admits alphabetically earlier candidate (L357)
    class _FakeRouter:
        async def fallback_chain(self, _model: str) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(name="".join(["m", "1"]), provider="p"),
                SimpleNamespace(name="aaa-alt", provider="p"),
            ]

    fb = await _admitted_fallback_call(call, DomainCircuitBank(), _FakeRouter())  # type: ignore[arg-type]
    assert fb is not None and fb.model == "aaa-alt"

    # _run_with_retry exact attempt numbers (L454, L472), shared_failure (L424, L451, L468), and backoff math (L487, L488)
    sleeps: list[float] = []
    uniform_args: list[tuple[float, float]] = []
    recorded_failures: list[bool] = []

    async def _fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    def _fake_uniform(a: float, b: float) -> float:
        uniform_args.append((a, b))
        return 0.5

    class _SpyBank:
        def admit(self, _d: Any) -> bool:
            return True

        def record_success(self, _d: Any) -> None:
            return None

        def record_failure(self, _d: Any, *, shared: bool = False) -> None:
            recorded_failures.append(shared)

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
    monkeypatch.setattr(conductor_mod.random, "uniform", _fake_uniform)

    tier_cfg = SimpleNamespace(max_llm_retries=4, initial_backoff=3.0, timeout=5.0)
    hook_warns.clear()

    async def _raise_timeout(*_a: Any, **_kw: Any) -> str:
        raise TimeoutError("slow")

    monkeypatch.setattr(conductor_mod, "_call_gateway", _raise_timeout)
    with pytest.raises(LLMProviderError):
        await _run_with_retry(call, "p", tier_cfg, 10, circuits=_SpyBank())  # type: ignore[arg-type]
    assert [kw["attempt"] for ev, kw in hook_warns if ev == "llm_timeout"] == [1, 2, 3, 4]
    assert recorded_failures == [False, False, False, False]
    assert sleeps == [3.5, 6.5, 12.5]
    assert uniform_args == [(0, 1), (0, 1), (0, 1)]

    # Retryable non-EffectNotApplied error with ConnectError __cause__ must NOT mark shared_failure=True (L468)
    sleeps.clear()
    recorded_failures.clear()
    hook_warns.clear()
    tier_cfg3 = SimpleNamespace(max_llm_retries=3, initial_backoff=2.0, timeout=5.0)

    async def _raise_503_with_connect_cause(*_a: Any, **_kw: Any) -> str:
        req = httpx.Request("POST", "http://gw")
        err = httpx.HTTPStatusError("503", request=req, response=httpx.Response(503, request=req))
        raise err from httpx.ConnectError("wrapped")

    monkeypatch.setattr(conductor_mod, "_call_gateway", _raise_503_with_connect_cause)
    with pytest.raises(LLMProviderError):
        await _run_with_retry(call, "p", tier_cfg3, 10, circuits=_SpyBank())  # type: ignore[arg-type]
    assert [kw["attempt"] for ev, kw in hook_warns if ev == "llm_transient_error"] == [1, 2, 3]
    assert recorded_failures == [False, False, False]
    await _assert_conductor_run_task_logging(rec_awarn, monkeypatch)


@pytest.mark.asyncio
async def test_conductor_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exact contracts for retry status set, frozen call, backoff math, fallback skip, and logging."""
    assert {429, 502, 503, 504} == _RETRYABLE_STATUS_CODES
    assert inspect.signature(build_conductor).parameters["use_json_mode"].default is False
    assert inspect.signature(_call_gateway).parameters["invocation_number"].default == 0
    assert hasattr(run_task, "__wrapped__")

    call = ConductorCall(model="m1", base_url="http://gw", api_key="k", system_prompt="s")
    with pytest.raises(FrozenInstanceError):
        call.model = "other"  # type: ignore[misc]

    # _governed_completion reads choices[0] even when choices[-1] is non-dict (L169)
    class _MultiChoiceEgress:
        async def complete(self, **_kw: object) -> SimpleNamespace:
            return SimpleNamespace(body={"choices": [{"message": {"content": "first"}}, "bad"]})

    assert (
        await _governed_completion(
            call,
            "prompt",
            128,
            _MultiChoiceEgress(),  # type: ignore[arg-type]
            ("r", "n", "a"),
            0,
            "ws",
            "proj",
        )
        == "first"
    )

    # _derived_identity preserves correlation_id when set and generates non-empty fallback (L186)
    monkeypatch.setattr(
        conductor_mod,
        "current_execution_context",
        lambda: SimpleNamespace(as_log_fields=lambda: {"correlation_id": "corr-1"}),
    )
    assert _derived_identity() == ("corr-1", "llm:corr-1", "attempt:corr-1")
    monkeypatch.setattr(
        conductor_mod,
        "current_execution_context",
        lambda: SimpleNamespace(as_log_fields=lambda: {}),
    )
    r_id, n_id, a_id = _derived_identity()
    assert r_id and n_id == f"llm:{r_id}" and a_id == f"attempt:{r_id}"

    # _call_gateway status parsing (L287-289), response 200 (L296), hook warning exc_info=True (L305), choices[0] (L306)
    class _FakeClient:
        def __init__(self, outcome: Any) -> None:
            self._outcome = outcome

        async def complete(self, *_a: Any, **_kw: Any) -> Any:
            if isinstance(self._outcome, Exception):
                raise self._outcome
            return self._outcome

    for msg, expected_code in (
        ("err status=503 extra status=999", 503),
        ("err status=", 500),
        ("err status=notint", 500),
    ):
        monkeypatch.setattr(
            conductor_mod,
            "build_model_chat_client",
            lambda *_a, _m=msg, **_kw: _FakeClient(RuntimeError(_m)),
        )
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            await _call_gateway(call, "p", 10, 1.0)
        assert exc_info.value.response.status_code == expected_code

    seen_responses: list[httpx.Response] = []
    monkeypatch.setattr(
        conductor_mod,
        "build_model_chat_client",
        lambda *_a, **_kw: _FakeClient(
            {"choices": [{"message": {"content": "first"}}, {"message": {"content": "second"}}]}
        ),
    )
    out_ok = await _call_gateway(
        call, "p", 10, 1.0, on_response=lambda _d, resp: seen_responses.append(resp)
    )
    assert out_ok == "first"
    assert seen_responses[0].status_code == 200

    hook_warns: list[tuple[str, dict[str, Any]]] = []

    async def _rec_awarn(event: str, **kw: Any) -> None:
        hook_warns.append((event, kw))

    monkeypatch.setattr(
        conductor_mod,
        "logger",
        SimpleNamespace(awarning=_rec_awarn, ainfo=lambda *_a, **_kw: asyncio.sleep(0)),
    )
    await _call_gateway(
        call, "p", 10, 1.0, on_response=lambda _d, _r: (_ for _ in ()).throw(RuntimeError("hook"))
    )
    assert hook_warns[-1][0] == "conductor_on_response_hook_failed"
    assert hook_warns[-1][1]["exc_info"] is True
    await _assert_conductor_retry_and_run_task(call, hook_warns, _rec_awarn, monkeypatch)
