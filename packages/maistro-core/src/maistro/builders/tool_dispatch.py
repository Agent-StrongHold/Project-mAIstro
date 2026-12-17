"""Builders tool dispatch and pack gates (SPEC-121526-2cb5)."""

from __future__ import annotations

import json
import os
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from maistro.builders.bash_guard import guard_compound_shell_argv_error
from maistro.builders.errors import BlockedCommandError
from maistro.builders.packs.compile import AdapterProfile, compile_pack, load_pack_from_directory
from maistro.builders.packs.policy import (
    Autonomy,
    tool_allowed_by_pack,
    tool_permitted_for_profile,
)
from maistro.builders.packs.schema import PackTrust
from maistro.builders.session import BuilderSession

_PYTEST_BOOL_FLAGS: frozenset[str] = frozenset(
    {
        "-v",
        "-vv",
        "-q",
        "-qq",
        "-x",
        "-s",
        "-l",
        "--verbose",
        "--quiet",
        "--exitfirst",
        "--showlocals",
        "--no-header",
        "--lf",
        "--last-failed",
        "--ff",
        "--failed-first",
        "--co",
        "--collect-only",
        "--strict-markers",
    }
)

_PYTEST_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "-k",
        "-m",
        "-r",
        "--maxfail",
        "--tb",
        "--ignore",
        "--deselect",
    }
)


@dataclass(frozen=True)
class BuildersTurnContext:
    """Pack trust and autonomy for one interactive turn."""

    profile: AdapterProfile | None = None
    autonomy: Autonomy = "auto"


def turn_context_from_env() -> BuildersTurnContext:
    """Adapter boundary: map install-time / operator env to turn context."""
    profile: AdapterProfile | None = None
    pack_dir = os.environ.get("MAISTRO_BUILDERS_PACK_DIR", "").strip()
    if pack_dir:
        root = Path(pack_dir).expanduser()
        manifest, files = load_pack_from_directory(root)
        profile = compile_pack(manifest, files=files)
    else:
        trust = os.environ.get("MAISTRO_BUILDERS_PACK_TRUST", "verified").strip().lower()
        if trust == "inferred":
            profile = AdapterProfile(
                pack_id="inferred-gateway",
                cache_key="inferred:env",
                trust=PackTrust.INFERRED,
                wire={},
                system_prompt_resolved="",
            )
    mode = os.environ.get("MAISTRO_BUILDERS_AUTONOMY", "auto").strip().lower() or "auto"
    autonomy: Autonomy = "auto"
    if mode in ("auto", "supervised", "stage_gated"):
        autonomy = mode  # type: ignore[assignment]
    return BuildersTurnContext(profile=profile, autonomy=autonomy)


def gate_tool(name: str, ctx: BuildersTurnContext) -> str | None:
    """Return a tool error when pack trust / autonomy denies ``name``."""
    if ctx.profile is None:
        return None
    if tool_permitted_for_profile(ctx.profile, name, autonomy=ctx.autonomy):
        return None
    if not tool_allowed_by_pack(ctx.profile, name):
        return f"[tool error] pack {ctx.profile.pack_id} does not allow {name}"
    return f"[tool error] pack trust {ctx.profile.trust.value} blocks {name} under this autonomy"


def _glued_long_flag_is_allowed(token: str) -> bool:
    flag, sep, value = token.partition("=")
    return bool(sep) and flag in _PYTEST_VALUE_FLAGS and bool(value)


def _glued_short_flag_is_allowed(token: str) -> bool:
    return len(token) > 2 and token[:2] in _PYTEST_VALUE_FLAGS


def _validate_pytest_tokens(tokens: list[str]) -> list[str]:
    validated: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token in _PYTEST_BOOL_FLAGS:
            validated.append(token)
            i += 1
            continue
        if token in _PYTEST_VALUE_FLAGS:
            if i + 1 >= len(tokens):
                raise BlockedCommandError(f"pytest flag {token!r} is missing its value")
            validated.append(token)
            validated.append(tokens[i + 1])
            i += 2
            continue
        if token.startswith("--"):
            if _glued_long_flag_is_allowed(token):
                validated.append(token)
                i += 1
                continue
            raise BlockedCommandError(f"pytest argument not allowed: {token!r}")
        if token.startswith("-"):
            if _glued_short_flag_is_allowed(token):
                validated.append(token)
                i += 1
                continue
            raise BlockedCommandError(f"pytest argument not allowed: {token!r}")
        validated.append(token)
        i += 1
    return validated


def validate_pytest_args(args: str) -> list[str]:
    if not args.strip():
        return []
    try:
        tokens = shlex.split(args)
    except ValueError as exc:
        raise BlockedCommandError(f"Unparseable pytest args: {exc}") from exc
    return _validate_pytest_tokens(tokens)


def _tool_read_file(sandbox: Any, inputs: dict[str, Any]) -> str:
    return str(sandbox.read_file(inputs["path"]))


def _tool_write_file(sandbox: Any, inputs: dict[str, Any]) -> str:
    sandbox.write_file(inputs["path"], inputs["content"])
    return f"wrote {inputs['path']}"


def _tool_edit_file(sandbox: Any, inputs: dict[str, Any]) -> str:
    return str(sandbox.edit_file(inputs["path"], inputs["old_string"], inputs["new_string"]))


def _tool_run_tests(sandbox: Any, inputs: dict[str, Any]) -> str:
    argv = ["python", "-m", "pytest", *validate_pytest_args(inputs.get("args") or "")]
    return str(sandbox.run_argv(argv))


def _tool_run_lint(sandbox: Any, inputs: dict[str, Any]) -> str:
    del inputs
    return str(sandbox.run_argv(["ruff", "check", "."]))


def _tool_git_status(sandbox: Any, inputs: dict[str, Any]) -> str:
    del inputs
    return str(sandbox.run_argv(["git", "status"]))


def _tool_git_diff(sandbox: Any, inputs: dict[str, Any]) -> str:
    del inputs
    return str(sandbox.diff())


def _tool_search(sandbox: Any, inputs: dict[str, Any]) -> str:
    return json.dumps(sandbox.search(inputs["pattern"], glob=inputs.get("glob", "**/*.py")))


_SAFE_TOOL_HANDLERS: dict[str, Callable[[Any, dict[str, Any]], str]] = {
    "read_file": _tool_read_file,
    "write_file": _tool_write_file,
    "edit_file": _tool_edit_file,
    "run_tests": _tool_run_tests,
    "run_lint": _tool_run_lint,
    "git_status": _tool_git_status,
    "git_diff": _tool_git_diff,
    "search": _tool_search,
}


def dispatch_safe_tool(
    sandbox: Any,
    name: str,
    inputs: dict[str, Any],
    ctx: BuildersTurnContext,
) -> str | None:
    """Handle structured tools that use fixed argv (shell=False). Returns None if unrecognised."""
    blocked = gate_tool(name, ctx)
    if blocked is not None:
        return blocked
    handler = _SAFE_TOOL_HANDLERS.get(name)
    if handler is None:
        return None
    return handler(sandbox, inputs)


def run_command_argv_error(inputs: dict[str, Any]) -> str | None:
    argv = inputs.get("argv")
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(token, str) and token for token in argv)
    ):
        return "[tool error] run_command requires a non-empty string argv"
    if any(token in {";", "|", "&", "<", ">", "`"} for token in argv):
        return "[tool error] shell metacharacters are not valid argv"
    return None


def dispatch_builders_tool(
    session: BuilderSession,
    name: str,
    inputs: dict[str, Any],
    ctx: BuildersTurnContext | None = None,
) -> str:
    turn_ctx = ctx if ctx is not None else turn_context_from_env()
    sandbox = session.sandbox
    try:
        result = dispatch_safe_tool(sandbox, name, inputs, turn_ctx)
        if result is not None:
            return result
        if name == "run_command":
            argv_error = run_command_argv_error(inputs)
            if argv_error is not None:
                return argv_error
            blocked = gate_tool("run_command", turn_ctx)
            if blocked is not None:
                return blocked
            compound_error = guard_compound_shell_argv_error(inputs["argv"])
            if compound_error is not None:
                return compound_error
            return str(sandbox.run_argv(inputs["argv"], timeout=inputs.get("timeout", 30)))
    except Exception as exc:
        return f"[tool error] {exc}"
    return f"[unknown tool] {name}"
