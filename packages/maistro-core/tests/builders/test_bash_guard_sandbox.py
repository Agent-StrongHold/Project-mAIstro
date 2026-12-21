"""Sandbox + compound-bash integration (SPEC-121526-2cb5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from maistro.builders.bash_guard import (
    compound_shell_verdict,
    guard_compound_shell_argv_error,
    shell_script_from_argv,
)
from maistro.builders.errors import BlockedCommandError
from maistro.builders.sandbox import SandboxedShell
from maistro.builders.session import BuilderSession
from maistro.builders.tool_dispatch import dispatch_builders_tool, turn_context_from_env


@pytest.fixture()
def shell(tmp_path: Path) -> SandboxedShell:
    return SandboxedShell(tmp_path)


class _ArgvSandbox:
    def __init__(self) -> None:
        self.argv: list[str] | None = None

    def run_argv(self, argv: list[str], *, timeout: int = 30) -> str:
        del timeout
        self.argv = list(argv)
        return "ran"


@pytest.mark.ac("SPEC-121526-2cb5/AC-7")
def test_shell_script_from_argv_extracts_c_string() -> None:
    assert shell_script_from_argv(["bash", "-c", "echo hi"]) == "echo hi"


@pytest.mark.ac("SPEC-121526-2cb5/AC-7")
def test_compound_shell_verdict_denies_rm_rf_fragment() -> None:
    assert compound_shell_verdict("echo ok && rm -rf .") == "deny"


@pytest.mark.ac("SPEC-121526-2cb5/AC-8")
def test_guard_maps_unterminated_quote_to_dispatch_error() -> None:
    err = guard_compound_shell_argv_error(["sh", "-c", "echo 'broken"])
    assert err is not None and "tool error" in err


@pytest.mark.ac("SPEC-121526-2cb5/AC-7")
def test_sandbox_run_argv_blocks_compound_denied_script(shell: SandboxedShell) -> None:
    with pytest.raises(BlockedCommandError, match="compound shell"):
        shell.run_argv(["sh", "-c", "echo ok && rm -rf workspace"])


@pytest.mark.ac("SPEC-121526-2cb5/AC-7")
def test_dispatch_run_command_never_reaches_sandbox_on_denied_compound() -> None:
    sandbox = _ArgvSandbox()
    session = BuilderSession(sandbox=sandbox)  # type: ignore[arg-type]
    out = dispatch_builders_tool(
        session,
        "run_command",
        {"argv": ["sh", "-c", "echo ok && rm -rf ."]},
        turn_context_from_env(),
    )
    assert sandbox.argv is None
    assert "tool error" in out


def test_turn_context_loads_pack_from_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pack.yaml").write_text(
        "id: env-pack\ntrust: verified\nsections:\n  main: prompt.md\n",
        encoding="utf-8",
    )
    (tmp_path / "prompt.md").write_text("pack system body", encoding="utf-8")
    monkeypatch.setenv("MAISTRO_BUILDERS_PACK_DIR", str(tmp_path))
    monkeypatch.delenv("MAISTRO_BUILDERS_PACK_TRUST", raising=False)
    ctx = turn_context_from_env()
    assert ctx.profile is not None
    assert ctx.profile.pack_id == "env-pack"
    assert ctx.profile.system_prompt_resolved == "pack system body"
