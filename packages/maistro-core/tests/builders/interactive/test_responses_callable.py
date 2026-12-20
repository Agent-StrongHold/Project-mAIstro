"""Key/base-URL resolution for the builders LiteLLM callable.

Least-privilege sandboxes carry only a LiteLLM *virtual* key, so the key
chain must accept LITELLM_API_KEY / LITELLM_VIRTUAL_KEY — otherwise the
agent silently degrades to stub responses.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from maistro.builders.responses_callable import (
    LiteLLMCallable,
    _api_key,
    _base_url,
)

_ALL_KEY_VARS = (
    "LITELLM_MASTER_KEY",
    "LITELLM_PROXY_KEY",
    "LITELLM_API_KEY",
    "LITELLM_VIRTUAL_KEY",
)
_ALL_URL_VARS = ("LITELLM_URL", "LITELLM_BASE_URL", "LITELLM_PROXY_URL")


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _ALL_KEY_VARS + _ALL_URL_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.mark.parametrize("var", _ALL_KEY_VARS)
def test_api_key_accepts_every_alias(monkeypatch: pytest.MonkeyPatch, var: str) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv(var, "sk-test-123")
    assert _api_key() == "sk-test-123"


def test_api_key_precedence_master_over_virtual(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "sk-virtual")
    monkeypatch.setenv("LITELLM_MASTER_KEY", "sk-master")
    assert _api_key() == "sk-master"


def test_api_key_empty_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    assert _api_key() == ""


def test_virtual_key_alone_configures_callable(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sandbox posture: base URL + virtual key only — no stub fallback."""
    _clear_env(monkeypatch)
    monkeypatch.setenv("LITELLM_BASE_URL", "http://gateway.example:4000")
    monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "sk-virtual")
    assert LiteLLMCallable()._is_configured() is True
    assert _base_url() == "http://gateway.example:4000"


def test_unconfigured_returns_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    result = LiteLLMCallable()(messages=[{"role": "user", "content": "hi"}])
    assert result["stop_reason"] == "end_turn"
    assert "not configured" in result["content"]


def test_docker_compose_litellm_hostname_rewrites_to_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Compose-internal `litellm` host is rewritten for host-side builders."""
    from maistro.builders import responses_callable as rc

    _clear_env(monkeypatch)
    monkeypatch.setenv("LITELLM_URL", "http://litellm:4000")
    monkeypatch.setattr(rc, "_env_loaded", False)
    assert _base_url() == "http://127.0.0.1:4000"


def test_ensure_env_loaded_rewrites_after_dotenv_outside_pytest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Non-pytest path: load .env then rewrite compose hostnames (diff-coverage)."""
    from maistro.builders import responses_callable as rc

    (tmp_path / ".env").write_text("LITELLM_URL=http://litellm:4000\n", encoding="utf-8")

    _clear_env(monkeypatch)
    monkeypatch.setattr(rc, "_env_loaded", False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(
        "maistro.builders.repo_root.find_maistro_engine_root",
        lambda start=None: tmp_path,
    )
    rc._ensure_env_loaded()
    assert os.environ.get("LITELLM_URL") == "http://127.0.0.1:4000"


def test_find_maistro_engine_root_prefers_valid_env_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from maistro.builders import repo_root

    env_root = tmp_path / "env-root"
    env_root.mkdir()
    (env_root / "docker-compose.yml").write_text("services:\n  maistro-engine:\n", encoding="utf-8")
    (env_root / "pyproject.toml").write_text(
        '[project]\nname = "maistro-workspace"\n', encoding="utf-8"
    )

    monkeypatch.setenv("MAISTRO_REPO_ROOT", str(env_root))
    assert repo_root.find_maistro_engine_root(start=tmp_path) == env_root.resolve()


def test_find_maistro_engine_root_walks_upward_when_env_invalid_or_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from maistro.builders import repo_root

    repo = tmp_path / "repo"
    nested = repo / "packages" / "sub"
    nested.mkdir(parents=True)
    (repo / "docker-compose.yml").write_text("services:\n  maistro-engine:\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "maistro-workspace"\n', encoding="utf-8"
    )

    invalid_env = tmp_path / "not-an-engine"
    invalid_env.mkdir()
    monkeypatch.setenv("MAISTRO_REPO_ROOT", str(invalid_env))
    assert repo_root.find_maistro_engine_root(start=nested) == repo.resolve()


def test_find_maistro_engine_root_returns_none_when_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from maistro.builders import repo_root

    monkeypatch.delenv("MAISTRO_REPO_ROOT", raising=False)
    empty = tmp_path / "isolated"
    empty.mkdir()
    # Guard against walking out of tmp_path into a real workspace ancestor.
    monkeypatch.setattr(repo_root, "_is_engine_root", lambda _d: False)
    assert repo_root.find_maistro_engine_root(start=empty) is None


def test_is_engine_root_handles_compose_and_pyproject_edge_cases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from maistro.builders import repo_root

    # Missing docker-compose.yml -> False
    no_compose = tmp_path / "no-compose"
    no_compose.mkdir()
    assert repo_root._is_engine_root(no_compose) is False

    # docker-compose.yml without maistro-engine service -> False
    wrong_compose = tmp_path / "wrong-compose"
    wrong_compose.mkdir()
    (wrong_compose / "docker-compose.yml").write_text("services:\n  redis:\n", encoding="utf-8")
    assert repo_root._is_engine_root(wrong_compose) is False

    # Valid docker-compose.yml without pyproject.toml -> True
    no_pyproject = tmp_path / "no-pyproject"
    no_pyproject.mkdir()
    (no_pyproject / "docker-compose.yml").write_text(
        "services:\n  maistro-engine:\n", encoding="utf-8"
    )
    assert repo_root._is_engine_root(no_pyproject) is True

    # Valid docker-compose.yml with unrelated pyproject.toml -> False
    other_pyproject = tmp_path / "other-pyproject"
    other_pyproject.mkdir()
    (other_pyproject / "docker-compose.yml").write_text(
        "services:\n  maistro-engine:\n", encoding="utf-8"
    )
    (other_pyproject / "pyproject.toml").write_text(
        '[project]\nname = "other-pkg"\n', encoding="utf-8"
    )
    assert repo_root._is_engine_root(other_pyproject) is False

    # OSError reading docker-compose.yml -> False
    real_read_text = Path.read_text

    def _fail_compose(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "docker-compose.yml":
            raise OSError("unreadable compose")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _fail_compose)
    assert repo_root._is_engine_root(other_pyproject) is False

    # OSError reading pyproject.toml -> True (compose already matched)
    def _fail_pyproject(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "pyproject.toml":
            raise OSError("unreadable pyproject")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _fail_pyproject)
    assert repo_root._is_engine_root(other_pyproject) is True


# ── 429 back-off (rate-limit pacing) ─────────────────────────────────────────


class _GatewayReply:
    """A gateway response; ``headers=None`` models a reply that carries none."""

    def __init__(
        self,
        status_code: int,
        *,
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self.text = text
        if headers is not None:
            self.headers = headers

    def json(self) -> dict[str, object]:
        return {
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        }


def _scripted_gateway(
    monkeypatch: pytest.MonkeyPatch, replies: list[_GatewayReply]
) -> tuple[list[str], list[float]]:
    """Serve ``replies`` in order; return the posted URLs and the recorded sleeps."""
    from types import SimpleNamespace

    from maistro.builders import responses_callable as rc

    _clear_env(monkeypatch)
    monkeypatch.setenv("LITELLM_URL", "http://gw.test:4000")
    monkeypatch.setenv("LITELLM_MASTER_KEY", "sk-test")
    posted: list[str] = []
    sleeps: list[float] = []
    remaining = list(replies)

    def fake_post(url: str, **_kwargs: object) -> _GatewayReply:
        posted.append(url)
        return remaining.pop(0)

    monkeypatch.setattr(rc, "_post", fake_post)
    # No real waiting: the pacer's sleeps are recorded instead of slept.
    monkeypatch.setattr(rc, "_time", SimpleNamespace(sleep=sleeps.append))
    return posted, sleeps


@pytest.mark.parametrize(
    ("headers", "expected_wait"),
    [
        pytest.param({"retry-after": "7"}, 7.0, id="honours-retry-after"),
        pytest.param({"retry-after": "600"}, 120.0, id="caps-a-long-retry-after"),
        pytest.param({"retry-after": "soon"}, 60.0, id="unparseable-retry-after"),
        pytest.param({}, 60.0, id="no-retry-after-header"),
        pytest.param(None, 60.0, id="reply-without-headers"),
    ],
)
def test_rate_limited_call_backs_off_then_returns_the_retried_answer(
    monkeypatch: pytest.MonkeyPatch,
    headers: dict[str, str] | None,
    expected_wait: float,
) -> None:
    posted, sleeps = _scripted_gateway(
        monkeypatch,
        [_GatewayReply(429, headers=headers, text="slow down"), _GatewayReply(200, headers={})],
    )

    result = LiteLLMCallable(model="m")([{"role": "user", "content": "hi"}])

    assert posted == ["http://gw.test:4000/v1/chat/completions"] * 2
    assert sleeps == [expected_wait]
    assert result == {
        "content": "ok",
        "stop_reason": "stop",
        "usage": {"input_tokens": 3, "output_tokens": 2},
    }


def test_persistent_rate_limit_stops_after_four_attempts_and_reports_the_last_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    posted, sleeps = _scripted_gateway(
        monkeypatch,
        [
            _GatewayReply(429, headers={"retry-after": "1"}, text=f"slow down #{attempt}")
            for attempt in range(1, 5)
        ],
    )

    with pytest.raises(RuntimeError, match=r"429: exhausted retries\. Last: slow down #4$"):
        LiteLLMCallable(model="m")([{"role": "user", "content": "hi"}])

    # One try plus three retries, each preceded by its own back-off — and no fifth post.
    assert len(posted) == 4
    assert sleeps == [1.0, 1.0, 1.0, 1.0]
