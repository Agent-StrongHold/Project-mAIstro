"""Agent loop for the builders interactive session."""

from __future__ import annotations

import asyncio
import functools
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from maistro.builders.named_ops import TurnOpJournal, execute_tool_with_journal
from maistro.builders.session import BuilderSession
from maistro.builders.tool_dispatch import (
    BuildersTurnContext,
    dispatch_builders_tool,
    turn_context_from_env,
    validate_pytest_args,
)

logger = logging.getLogger(__name__)

_DEFAULT_MODEL = (
    os.environ.get("MAISTRO_BUILDERS_MODEL")
    or os.environ.get("DEFAULT_MODEL")
    or "claude-sonnet-4-6"
)

_MODEL_TIERS: dict[str, str] = {
    "capable": os.environ.get("BUILDERS_MODEL_CAPABLE") or _DEFAULT_MODEL,
    "fast": (
        os.environ.get("BUILDERS_MODEL_FAST")
        or os.environ.get("BUILDERS_FAST_MODEL")
        or "claude-haiku-4-5"
    ),
}

_WORKER_TIER: dict[str, str] = {
    "arbiter": "fast",
    "scout": "fast",
    "quartermaster": "fast",
    "janitor": "fast",
    "frank": "capable",
    "mason": "capable",
    "auditor": "capable",
    "archie": "capable",
}


def model_for_worker(worker: str) -> str:
    tier = _WORKER_TIER.get(worker.lower(), "capable")
    try:
        from maistro.builders.model_selector import load_cache

        cache = load_cache()
        if cache and cache.get(f"{tier}_model"):
            return str(cache[f"{tier}_model"])
    except Exception:
        pass
    return _MODEL_TIERS[tier]


@dataclass
class AgentLoopConfig:
    max_turns: int = 10
    max_tokens: int = 8192
    model: str | None = None
    worker: str = "frank"
    system_prompt: str = (
        "You are a precise coding assistant working inside an isolated git worktree. "
        "Use the provided tools to read files, write changes, and run commands. "
        "Always confirm destructive actions before executing them. "
        "Never access paths outside the workspace root."
    )
    turn_context: BuildersTurnContext | None = None

    def resolved_model(self) -> str:
        return self.model or model_for_worker(self.worker)


def _validate_pytest_args(args: str) -> list[str]:
    return validate_pytest_args(args)


def _make_sandbox_tools(session: BuilderSession) -> list[dict[str, Any]]:
    del session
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


def _dispatch_tool(session: BuilderSession, name: str, inputs: dict[str, Any]) -> str:
    return dispatch_builders_tool(session, name, inputs)


class TurnRunner:
    """Executes one agent turn: sends messages to the LLM, handles tool calls."""

    def __init__(self, session: BuilderSession, config: AgentLoopConfig) -> None:
        self._session = session
        self._config = config
        self._llm: Callable[..., dict[str, Any]] | None = None
        self._canonical_attempt_id: str | None = None
        self._op_journal = TurnOpJournal(attempt_id=self._journal_attempt_id())
        self._turn_ctx = config.turn_context or turn_context_from_env()

    def bind_canonical_attempt(self, attempt_id: str) -> None:
        """Attach durable Attempt identity for named-op journal entries."""
        self._canonical_attempt_id = attempt_id

    def _journal_attempt_id(self) -> str:
        if self._canonical_attempt_id:
            return self._canonical_attempt_id
        return f"builders-{id(self._session)}"

    @property
    def op_journal(self) -> TurnOpJournal:
        return self._op_journal

    def set_llm(self, llm: Callable[..., dict[str, Any]]) -> None:
        self._llm = llm

    def _get_llm(self) -> Callable[..., dict[str, Any]]:
        if self._llm is None:
            from maistro.builders.responses_callable import LiteLLMCallable

            self._llm = LiteLLMCallable(model=self._config.resolved_model())
            logger.info(
                "auto-wired LiteLLM model=%s worker=%s",
                self._config.resolved_model(),
                self._config.worker,
            )
        return self._llm

    def _prepare_turn_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        full_messages = list(messages)
        profile = self._turn_ctx.profile
        pack_prompt = (profile.system_prompt_resolved if profile else "").strip()
        if pack_prompt and not any(
            item.get("role") == "system" for item in full_messages if isinstance(item, dict)
        ):
            full_messages.insert(0, {"role": "system", "content": pack_prompt})
        return full_messages

    def _dispatch_turn_tool(self, name: str, raw_input: dict[str, Any]) -> str:
        return dispatch_builders_tool(self._session, name, raw_input, self._turn_ctx)

    def _run_tool_blocks(self, content: Any) -> tuple[list[Any], list[dict[str, Any]]]:
        blocks = content if isinstance(content, list) else []
        tool_results: list[dict[str, Any]] = []
        for block in blocks:
            if not (isinstance(block, dict) and block.get("type") == "tool_use"):
                continue
            tool_out = execute_tool_with_journal(
                self._op_journal,
                block["name"],
                block.get("input", {}),
                self._dispatch_turn_tool,
            )
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block["id"],
                    "content": tool_out,
                }
            )
            logger.debug("tool=%s result_len=%d", block["name"], len(tool_out))
        return blocks, tool_results

    async def execute_turn(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        # One journal per outer execute_turn — RSI resumes by calling execute_turn
        # again on the same runner; step budget is per turn, not per session.
        self._op_journal = TurnOpJournal(attempt_id=self._journal_attempt_id())
        llm = self._get_llm()
        tools = _make_sandbox_tools(self._session)
        full_messages = self._prepare_turn_messages(messages)

        for _ in range(self._config.max_turns):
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

            blocks, tool_results = self._run_tool_blocks(result.get("content", ""))
            full_messages.append({"role": "assistant", "content": blocks})
            full_messages.append({"role": "user", "content": tool_results})

        return {
            "content": "(max turns reached)",
            "stop_reason": "max_turns",
            "messages": full_messages,
        }
