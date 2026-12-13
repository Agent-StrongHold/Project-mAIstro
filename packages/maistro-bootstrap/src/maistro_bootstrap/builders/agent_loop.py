"""Agent loop for the builders interactive session.

DEPRECATED (#2824): frozen legacy coding loop. No new consumers. Retirement target: 2026-06-30 (or when consumer migrations land). Migrate to pack-driven lanes / governed one-shot completions; delete once existing consumers are migrated.
"""

from __future__ import annotations

import json
import logging
import os
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from maistro_bootstrap.builders.errors import BlockedCommandError
from maistro_bootstrap.builders.session import BuilderSession

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model tier routing
#
# Each builder role maps to a capability tier.  LiteLLM resolves the alias
# to whichever provider the gateway is configured for, so "fast" might be
# claude-haiku-4-5 today and gemini-flash-2 tomorrow — the builders never
# care about the underlying provider.
# ---------------------------------------------------------------------------

_DEFAULT_MODEL = (
    os.environ.get("MAISTRO_BUILDERS_MODEL")
    or os.environ.get("DEFAULT_MODEL")
    or "claude-sonnet-4-6"
)

# Builders picks the best model for each role; override any tier via env.
_MODEL_TIERS: dict[str, str] = {
    # Heavy reasoning: code generation, test writing, review
    "capable": os.environ.get("BUILDERS_MODEL_CAPABLE") or _DEFAULT_MODEL,
    # Fast/cheap: clarification, search, bookkeeping, setup
    "fast": (
        os.environ.get("BUILDERS_MODEL_FAST")
        or os.environ.get("BUILDERS_FAST_MODEL")
        or "claude-haiku-4-5"
    ),
}

# Worker → tier mapping.  Workers not listed default to "capable".
_WORKER_TIER: dict[str, str] = {
    "arbiter": "fast",  # clarification loop — quick back-and-forth
    "scout": "fast",  # search/lookup — cheap retrieval
    "quartermaster": "fast",  # env setup — deterministic, not creative
    "janitor": "fast",  # PR/issue cleanup — structured, low-complexity
    "frank": "capable",  # implementation — needs full reasoning
    "mason": "capable",  # test writing — needs to understand code deeply
    "auditor": "capable",  # review — needs full reasoning
    "archie": "capable",  # architecture — complex planning
}


def model_for_worker(worker: str) -> str:
    """Return the best model alias for a given worker name.

    Checks the benchmark cache first; falls back to _MODEL_TIERS defaults
    if the cache is missing or the gateway is unreachable.
    """
    tier = _WORKER_TIER.get(worker.lower(), "capable")
    # Try cached winner first (avoids network call on every session start)
    try:
        from maistro_bootstrap.builders.model_selector import load_cache

        cache = load_cache()
        if cache and cache.get(f"{tier}_model"):
            return str(cache[f"{tier}_model"])
    except Exception:
        pass
    return _MODEL_TIERS[tier]


@dataclass
class AgentLoopConfig:
    """Tunable parameters for the agent loop."""

    max_turns: int = 10
    max_tokens: int = 8192
    # None → resolved per-worker via model_for_worker(); set explicitly to override.
    model: str | None = None
    worker: str = "frank"
    # Restored at the #777 develop sync (352aea3f4): `system_prompt` had no
    # readers when the dead-code pass removed it, but M5-B evaluator-oracle
    # immunity introduced one — maistro_rsi.local_loop.make_builders_apply_patch
    # falls back to `config.system_prompt` when no genome strategy prompt is
    # supplied (packages/maistro-rsi/src/maistro_rsi/local_loop.py:755).
    system_prompt: str = (
        "You are a precise coding assistant working inside an isolated git worktree. "
        "Use the provided tools to read files, write changes, and run commands. "
        "Always confirm destructive actions before executing them. "
        "Never access paths outside the workspace root."
    )

    def resolved_model(self) -> str:
        return self.model or model_for_worker(self.worker)


# ---------------------------------------------------------------------------
# run_tests argument policy (#811)
#
# run_tests is a *safe* tool: it dispatches before the general run_command
# approval gate on the theory that its argv is fixed and shell-free. The
# model-supplied `args` string broke that theory — it used to be appended
# verbatim (``argv += extra.split()``), so ``-p evil_plugin`` made pytest
# import a module the model had just written into the sandbox. The model may
# select tests and shape output; it may never widen what pytest imports.
#
# Validation walks PARSED argv tokens (shlex), never substrings, so a benign
# node id like ``tests/test-plugin-flag.py`` cannot trip a ``-p`` substring
# check, and a dangerous flag cannot hide inside another token's value.
#
# Deliberately NOT allowlisted — every one can make pytest import or execute
# code the model chose: ``-p``/``--plugin`` (plugin load), ``-c``/
# ``--config-file`` (a config's ``addopts``/``plugins`` ini keys reopen the
# same hole), ``--pyargs`` (import arbitrary sys.path modules), ``-o``/
# ``--override-ini`` (rewrites ini at runtime), ``--import-mode``, ``-W``,
# ``--assert``, ``--rootdir``, ``--basetemp``, ``--junitxml``. Admitting any
# of these requires a separately governed policy change to the tables below
# — never a model-authored flag.
# ---------------------------------------------------------------------------

# Standalone flags (no value): test selection, verbosity, output shaping.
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

# Flags that consume a value, either separated (``-k expr``) or glued
# (``--maxfail=1``, ``-kexpr``).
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


def _glued_long_flag_is_allowed(token: str) -> bool:
    """``--maxfail=1`` yes; ``--config-file=evil.ini`` / ``--maxfail=`` no."""
    flag, sep, value = token.partition("=")
    return bool(sep) and flag in _PYTEST_VALUE_FLAGS and bool(value)


def _glued_short_flag_is_allowed(token: str) -> bool:
    """``-kexpr`` / ``-rA`` yes; boolean clusters (``-vx``) and ``-p`` no."""
    return len(token) > 2 and token[:2] in _PYTEST_VALUE_FLAGS


def _validate_pytest_args(args: str) -> list[str]:
    """Parse model-supplied pytest args and return allowlisted argv tokens.

    Raises :class:`BlockedCommandError` naming the first token outside the
    allowlist. The whole invocation is rejected — never a partial argv — so a
    model-controlled flag cannot ride along next to legitimate ones.
    """
    if not args.strip():
        return []
    try:
        tokens = shlex.split(args)
    except ValueError as exc:
        raise BlockedCommandError(f"Unparseable pytest args: {exc}") from exc
    return _validate_pytest_tokens(tokens)


def _validate_pytest_tokens(tokens: list[str]) -> list[str]:
    """Walk parsed pytest argv tokens; raise on the first non-allowlisted one."""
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
            # Glued long form: only allowlisted value flags with a non-empty
            # value. Everything else — ``--config-file=...``,
            # ``--override-ini=...`` — is rejected on the flag name itself.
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
        # Positional: a test path or node id. With ``--pyargs`` rejected these
        # can only name files under the pytest rootdir, and sandbox.run_argv
        # still path-checks every token before exec.
        validated.append(token)
        i += 1
    return validated


def _make_sandbox_tools(session: BuilderSession) -> list[dict[str, Any]]:
    """Return Anthropic-format tool definitions that delegate to the sandbox.

    Structured tools (run_tests, run_lint, git_status, git_diff) map to fixed
    argv lists executed with shell=False — no LLM-controlled string reaches the
    shell. run_tests' extra args are parsed and validated against a fixed
    pytest flag allowlist (#811) before exec. run_command uses the same
    structured argv contract and never accepts an implicit shell string.
    """
    return [
        {
            "name": "read_file",
            "description": "Read a file from the sandbox workspace.",
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Relative file path"}},
                "required": ["path"],
            },
        },
        {
            "name": "edit_file",
            "description": (
                "PREFERRED for changing an existing file: replace one exact string. "
                "`old_string` must match the file byte-for-byte (including indentation) "
                "and appear EXACTLY ONCE — include enough surrounding lines to be unique. "
                "`new_string` replaces it. Use this instead of write_file for edits so you "
                "don't rewrite (or accidentally reformat) the rest of the file."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {
                        "type": "string",
                        "description": "Exact text to replace; must be unique in the file.",
                    },
                    "new_string": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "old_string", "new_string"],
            },
        },
        {
            "name": "write_file",
            "description": (
                "Write a whole file. Use only for NEW files or full rewrites; prefer "
                "edit_file for changes to an existing file."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
        # --- structured safe tools (shell=False, fixed argv) ---
        {
            "name": "run_tests",
            "description": "Run pytest in the sandbox workspace. Prefer this over run_command for tests.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "args": {
                        "type": "string",
                        "description": (
                            "Extra pytest args, e.g. '-k my_test -q'. Allowlisted "
                            "test-selection/verbosity flags and test paths only; "
                            "plugin/config-loading flags (-p, -c, --pyargs, ...) "
                            "are rejected."
                        ),
                    }
                },
            },
        },
        {
            "name": "run_lint",
            "description": "Run ruff check on the sandbox workspace.",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "git_status",
            "description": "Show git status of the sandbox workspace.",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "git_diff",
            "description": "Show git diff of changes in the sandbox workspace.",
            "input_schema": {"type": "object", "properties": {}},
        },
        # --- structured command (validated and executed without a shell) ---
        {
            "name": "run_command",
            "description": (
                "Run one constrained command as argv in the sandbox. The command and "
                "arguments are passed without a shell; shell text, pipes, redirects, "
                "and command strings are not accepted. The executable must be a bare "
                "command name or a path inside the sandbox workspace."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "argv": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                    },
                    "timeout": {"type": "integer", "default": 30},
                },
                "required": ["argv"],
                "additionalProperties": False,
            },
        },
        {
            "name": "search",
            "description": "Search files in the workspace for a pattern.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "glob": {"type": "string", "default": "**/*.py"},
                },
                "required": ["pattern"],
            },
        },
    ]


def _dispatch_safe_tool(sandbox: Any, name: str, inputs: dict[str, Any]) -> str | None:
    """Handle structured tools that use fixed argv (shell=False). Returns None if unrecognised."""
    if name == "read_file":
        return str(sandbox.read_file(inputs["path"]))
    if name == "write_file":
        sandbox.write_file(inputs["path"], inputs["content"])
        return f"wrote {inputs['path']}"
    if name == "edit_file":
        return str(sandbox.edit_file(inputs["path"], inputs["old_string"], inputs["new_string"]))
    if name == "run_tests":
        argv = ["python", "-m", "pytest"]
        # #811: validate BEFORE exec — run_tests dispatches ahead of the
        # run_command approval gate, so the model must not be able to widen
        # pytest beyond selection/verbosity flags (e.g. `-p evil_plugin`).
        argv += _validate_pytest_args(inputs.get("args") or "")
        return str(sandbox.run_argv(argv))
    if name == "run_lint":
        return str(sandbox.run_argv(["ruff", "check", "."]))
    if name == "git_status":
        return str(sandbox.run_argv(["git", "status"]))
    if name == "git_diff":
        return str(sandbox.diff())
    if name == "search":
        return json.dumps(sandbox.search(inputs["pattern"], glob=inputs.get("glob", "**/*.py")))
    return None


def _run_command_argv(inputs: dict[str, Any]) -> str | None:
    """Return a tool error string, if any, for a model-supplied ``run_command`` argv."""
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


def _dispatch_tool(session: BuilderSession, name: str, inputs: dict[str, Any]) -> str:
    sandbox = session.sandbox
    try:
        result = _dispatch_safe_tool(sandbox, name, inputs)
        if result is not None:
            return result
        if name == "run_command":
            # This is deliberately run_argv: a model-authored command string
            # must never become an implicit ``sh -c`` invocation. The former
            # model-authored requires_human_approval gate (tracked follow-up
            # #329 / ADR-090726-9a4e) only bound cooperating models, so argv
            # validation now enforces the constraint at the dispatch layer;
            # the ADR still routes interactive approval toward crypto-bound
            # decisions. Residual risk until then.
            argv_error = _run_command_argv(inputs)
            if argv_error is not None:
                return argv_error
            return str(sandbox.run_argv(inputs["argv"], timeout=inputs.get("timeout", 30)))
    except Exception as exc:
        return f"[tool error] {exc}"
    return f"[unknown tool] {name}"


class TurnRunner:
    """Executes one agent turn: sends messages to the LLM, handles tool calls.

    If no LLM is set explicitly via set_llm(), a LiteLLMCallable is
    auto-constructed using config.resolved_model() — which picks the right
    model tier for the current worker (fast vs capable).
    """

    def __init__(self, session: BuilderSession, config: AgentLoopConfig) -> None:
        self._session = session
        self._config = config
        self._llm: Callable[..., dict[str, Any]] | None = None

    def set_llm(self, llm: Callable[..., dict[str, Any]]) -> None:
        self._llm = llm

    def _get_llm(self) -> Callable[..., dict[str, Any]]:
        if self._llm is None:
            from maistro_bootstrap.builders.responses_callable import LiteLLMCallable

            self._llm = LiteLLMCallable(model=self._config.resolved_model())
            logger.info(
                "auto-wired LiteLLM model=%s worker=%s",
                self._config.resolved_model(),
                self._config.worker,
            )
        return self._llm

    async def execute_turn(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        import asyncio
        import functools

        llm = self._get_llm()
        tools = _make_sandbox_tools(self._session)
        full_messages = list(messages)

        for _ in range(self._config.max_turns):
            # Run the sync HTTP call in a thread so it doesn't block the event loop.
            call = functools.partial(
                llm,
                full_messages,
                tools=tools,
                max_tokens=self._config.max_tokens,
            )
            result = await asyncio.to_thread(call)

            if result.get("stop_reason") != "tool_use":
                self._session.add_assistant(result.get("content", ""))
                return result

            # Tool use loop
            tool_results = []
            content = result.get("content", "")
            # content may be a list of blocks when tools fire
            blocks = content if isinstance(content, list) else []
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tool_out = _dispatch_tool(self._session, block["name"], block.get("input", {}))
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block["id"],
                            "content": tool_out,
                        }
                    )
                    logger.debug("tool=%s result_len=%d", block["name"], len(tool_out))

            full_messages.append({"role": "assistant", "content": blocks})
            full_messages.append({"role": "user", "content": tool_results})

        return {
            "content": "(max turns reached)",
            "stop_reason": "max_turns",
            # The accumulated transcript: seed messages plus every tool_use/
            # tool_result exchange this budget consumed. "max_turns" is an
            # INTERNAL budget stop — the model was cut off mid-work, it did not
            # choose to finish. A caller that wants the work to continue must
            # resume from this transcript; quoting the sentinel back to the
            # model as its own words makes it believe it announced running out
            # of turns, so it apologises and stops instead of working.
            "messages": full_messages,
        }
