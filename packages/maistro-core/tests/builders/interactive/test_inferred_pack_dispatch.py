"""Integration: inferred pack trust blocks mutating tools (SPEC-121526-2cb5/AC-4)."""

from __future__ import annotations

from typing import Any

import pytest

from maistro.builders.session import BuilderSession
from maistro.builders.tool_dispatch import (
    dispatch_builders_tool,
    dispatch_safe_tool,
    gate_tool,
    turn_context_from_env,
)


class _Sandbox:
    def write_file(self, path: str, content: str) -> None:
        self.last = (path, content)

    def read_file(self, path: str) -> str:
        return "ok"


@pytest.mark.ac("SPEC-121526-2cb5/AC-4")
def test_inferred_pack_env_blocks_write_file_without_touching_disk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAISTRO_BUILDERS_PACK_TRUST", "inferred")
    monkeypatch.setenv("MAISTRO_BUILDERS_AUTONOMY", "auto")
    sandbox = _Sandbox()
    ctx = turn_context_from_env()
    result = dispatch_safe_tool(sandbox, "write_file", {"path": "x.py", "content": "bad"}, ctx)
    assert result is not None and "blocks write_file" in result
    assert not hasattr(sandbox, "last")


@pytest.mark.ac("SPEC-121526-2cb5/AC-4")
def test_inferred_pack_allows_read_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAISTRO_BUILDERS_PACK_TRUST", "inferred")
    sandbox: Any = _Sandbox()
    ctx = turn_context_from_env()
    assert dispatch_safe_tool(sandbox, "read_file", {"path": "x.py"}, ctx) == "ok"


def test_verified_pack_trust_does_not_install_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAISTRO_BUILDERS_PACK_TRUST", "verified")
    ctx = turn_context_from_env()
    assert ctx.profile is None
    assert gate_tool("write_file", ctx) is None


def test_inferred_supervised_allows_mutating_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAISTRO_BUILDERS_PACK_TRUST", "inferred")
    monkeypatch.setenv("MAISTRO_BUILDERS_AUTONOMY", "supervised")
    sandbox = _Sandbox()
    session = BuilderSession(sandbox=sandbox)  # type: ignore[arg-type]
    out = dispatch_builders_tool(
        session, "write_file", {"path": "y.py", "content": "ok"}, turn_context_from_env()
    )
    assert out.startswith("wrote")
    assert sandbox.last == ("y.py", "ok")


def test_autonomy_env_default_and_empty_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAISTRO_BUILDERS_AUTONOMY", raising=False)
    assert turn_context_from_env().autonomy == "auto"
    monkeypatch.setenv("MAISTRO_BUILDERS_AUTONOMY", "  ")
    assert turn_context_from_env().autonomy == "auto"


def test_inferred_blocks_edit_file_under_auto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAISTRO_BUILDERS_PACK_TRUST", "inferred")
    monkeypatch.setenv("MAISTRO_BUILDERS_AUTONOMY", "auto")
    err = gate_tool("edit_file", turn_context_from_env())
    assert err is not None and "blocks edit_file" in err
