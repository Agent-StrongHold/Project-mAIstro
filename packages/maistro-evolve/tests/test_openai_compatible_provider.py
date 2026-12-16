from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from maistro_evolve.executable_terminal_runner import build_provider
from maistro_evolve.providers import CodexCliProvider, OpenAICompatibleProvider


@pytest.mark.asyncio
async def test_openai_compatible_provider_posts_chat_completion() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "[]"}}]})

    provider = OpenAICompatibleProvider(
        model="test-model",
        base_url="https://gateway.example/v1/",
        api_key="secret",
        transport=httpx.MockTransport(handler),
    )

    response = await provider("hello", temperature=0.0, max_tokens=20)

    assert response == "[]"
    assert captured["url"] == "https://gateway.example/v1/chat/completions"
    assert captured["authorization"] == "Bearer secret"
    assert captured["body"] == {
        "model": "test-model",
        "messages": [{"role": "user", "content": "hello"}],
        "temperature": 0.0,
        "max_tokens": 20,
    }


@pytest.mark.asyncio
async def test_openai_compatible_provider_requires_api_key_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "MAISTRO_OPENAI_API_KEY",
        "OPENAI_API_KEY",
        "LITELLM_API_KEY",
        "LITELLM_VIRTUAL_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    provider = OpenAICompatibleProvider(
        model="test-model",
        base_url="http://localhost:4000/v1",
        transport=httpx.MockTransport(lambda _request: httpx.Response(500)),
    )

    with pytest.raises(RuntimeError, match="requires an API key"):
        await provider("hello")


def test_runner_build_provider_selects_codex() -> None:
    provider = build_provider(provider_name="codex", model="test-model")

    assert isinstance(provider, CodexCliProvider)


def test_runner_build_provider_selects_openai_compatible() -> None:
    provider = build_provider(
        provider_name="openai-compatible",
        model="test-model",
        allow_unauthenticated_provider=True,
    )

    assert isinstance(provider, OpenAICompatibleProvider)


@pytest.mark.asyncio
async def test_openai_compatible_provider_mutation_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L19 (*, -> /,) and L24 (default timeout_seconds == 120.0)
    with pytest.raises(TypeError):
        OpenAICompatibleProvider("m")  # type: ignore[misc]
    for name in (
        "MAISTRO_OPENAI_API_KEY",
        "OPENAI_API_KEY",
        "LITELLM_API_KEY",
        "LITELLM_VIRTUAL_KEY",
        "CUSTOM_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    # L36, L37, L129, L131, L137, L140: api_key_env lookup, blank env ignored, _first_env fallback
    monkeypatch.setenv("CUSTOM_KEY", "  ")
    monkeypatch.setenv("OPENAI_API_KEY", "from-fallback-env")
    p_env = OpenAICompatibleProvider(
        model="m", base_url="https://gw.example/v1", api_key_env="CUSTOM_KEY"
    )
    assert p_env._timeout_seconds == 120.0
    assert p_env._api_key == "from-fallback-env"

    monkeypatch.setenv("CUSTOM_KEY", "from-custom-env")
    p_custom = OpenAICompatibleProvider(
        model="m", base_url="https://gw.example/v1", api_key_env="CUSTOM_KEY"
    )
    assert p_custom._api_key == "from-custom-env"

    # When api_key_env="" (empty string) and all fallback envs unset -> api_key is None (kills L36, L137)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    p_none = OpenAICompatibleProvider(model="m", base_url="https://gw.example/v1", api_key_env="")
    assert p_none._api_key is None

    # L75, L77: temperature=None / max_tokens=None omitted from JSON body (kills AndWithOr);
    # L116: multiple choices returns choices[0], NOT choices[-1]
    seen_bodies: list[dict[str, Any]] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "first-choice"}},
                    {"message": {"content": "last-choice"}},
                ]
            },
        )

    p_ok = OpenAICompatibleProvider(
        model="m",
        base_url="https://gw.example/v1",
        api_key="k",
        transport=httpx.MockTransport(ok_handler),
    )
    assert await p_ok("hi", temperature=None, max_tokens=None) == "first-choice"
    assert "temperature" not in seen_bodies[-1]
    assert "max_tokens" not in seen_bodies[-1]

    # L91, L92: HTTPStatusError wraps last exact 2000 chars of response.text
    p_http_err = OpenAICompatibleProvider(
        model="m",
        base_url="https://gw.example/v1",
        api_key="k",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(502, text=("P" * 50) + ("Q" * 2000))
        ),
    )
    with pytest.raises(RuntimeError) as ei_http:
        await p_http_err("hi")
    tail = str(ei_http.value).split("HTTP 502: ", 1)[1]
    assert len(tail) == 2000
    assert tail == "Q" * 2000

    # L96: generic httpx.HTTPError (e.g. ConnectError) wrapped as RuntimeError
    def raise_conn(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=req)

    p_conn = OpenAICompatibleProvider(
        model="m",
        base_url="https://gw.example/v1",
        api_key="k",
        transport=httpx.MockTransport(raise_conn),
    )
    with pytest.raises(RuntimeError, match="request failed"):
        await p_conn("hi")

    # L114: choices non-list (e.g. "not-a-list") AND choices=[] both raise RuntimeError (kills OrWithAnd)
    for bad_choices in ("not-a-list", []):
        p_bad = OpenAICompatibleProvider(
            model="m",
            base_url="https://gw.example/v1",
            api_key="k",
            transport=httpx.MockTransport(
                lambda _req, c=bad_choices: httpx.Response(200, json={"choices": c})
            ),
        )
        with pytest.raises(RuntimeError, match="no choices"):
            await p_bad("hi")
