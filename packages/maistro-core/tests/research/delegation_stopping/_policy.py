"""The one competent-model policy both delegation-stopping arms share (#3009).

Same contract as the #925 benchmark policy: the lab compares *structures*,
not model quality. The deterministic policy executes each Goal's minimal
program against the shared world, never guesses past a true dead end, and
records per-call surfaces so coordination overhead is measured, not
self-reported.

Two call surfaces, one policy:

- ``graph_llm_call()`` -- the ``llm_call(messages, model=..., temperature=...)``
  string-returning surface ``GraphRun``/``NodeRun`` drives, role-detected from
  the graph's system prompts. The delegate arm's specialist assignment travels
  in each specialist's system prompt (the same way production scopes a
  specialist's work), so the policy reads its assignment from messages.
- No tool-loop surface is needed: both arms are Graph arms (inline vs
  delegated fan-out) driven through canonical ``GraphRun`` execution.

Every call is tagged with a surface; the harness derives coordination calls
(calls that executed no program step) from that log -- never from a node's
self-description.
"""

from __future__ import annotations

import json
from typing import Any

from ..planning_benchmark._world import (
    TRANSIENT_ERROR_PREFIX,
    UNKNOWN_KEY_PREFIX,
    GoalSpec,
    GoalWorld,
)

#: Graph system prompts. PLANNER keeps the shipped default prompt
#: (``maistro.graph.types.DEFAULT_SYSTEM_PROMPTS``); the specialist and
#: aggregator nodes get lab system prompts that name their assignment.
_PLANNER_MARKER = "expert software planner"
_INLINE_MARKER = "single capable agent executing inline"
_SPECIALIST_MARKER = "specialist executor"
_AGGREGATOR_MARKER = "aggregation specialist"

_INLINE_ASSIGNMENT_MARKER = "assigned subtask indexes: "


def _marker(messages: list[dict[str, Any]], needle: str) -> bool:
    for message in messages:
        if message.get("role") == "system" and needle in str(message.get("content", "")):
            return True
    return False


def _assignment_indexes(text: str) -> tuple[int, ...]:
    """Parse an ``assigned subtask indexes`` tail, tolerating trailing prose."""
    return tuple(
        int(part) for part in (chunk.strip(" .,;") for chunk in text.split(",")) if part.isdigit()
    )


def _inline_assignment(messages: list[dict[str, Any]]) -> tuple[int, ...]:
    """Parse the inline prompt's declared program assignment (all steps)."""
    for message in messages:
        if message.get("role") != "system":
            continue
        content = str(message.get("content", ""))
        if _INLINE_ASSIGNMENT_MARKER in content:
            tail = content.split(_INLINE_ASSIGNMENT_MARKER, 1)[1].split("\n", 1)[0]
            return _assignment_indexes(tail)
    return ()


def _specialist_assignment(messages: list[dict[str, Any]]) -> tuple[int, ...] | None:
    """Parse the specialist system prompt's assigned subtask indexes."""
    for message in messages:
        if message.get("role") != "system":
            continue
        content = str(message.get("content", ""))
        if _SPECIALIST_MARKER in content and _INLINE_ASSIGNMENT_MARKER in content:
            tail = content.split(_INLINE_ASSIGNMENT_MARKER, 1)[1].split("\n", 1)[0]
            return _assignment_indexes(tail)
    return None


class StoppingRulesPolicy:
    """Deterministic competent model shared by the inline and delegate arms."""

    def __init__(
        self,
        spec: GoalSpec,
        world: GoalWorld,
        *,
        prompt_tokens_per_call: int = 40,
        completion_tokens_per_call: int = 30,
    ) -> None:
        self.spec = spec
        self.world = world
        self.prompt_tokens_per_call = prompt_tokens_per_call
        self.completion_tokens_per_call = completion_tokens_per_call
        self.calls_made = 0
        #: 1-based call ordinal -> (surface, program steps it executed)
        self.call_log: list[tuple[str, int]] = []

    # ------------------------------------------------------------------
    # accounting

    @property
    def llm_calls(self) -> int:
        return self.calls_made

    @property
    def substantive_calls(self) -> int:
        """Calls that executed at least one program step."""
        return sum(1 for _, steps in self.call_log if steps > 0)

    @property
    def coordination_calls(self) -> int:
        """Calls that executed no program step (pure structure overhead)."""
        return self.calls_made - self.substantive_calls

    def tool_calls_for_surface(self, prefix: str) -> int:
        return sum(steps for surface, steps in self.call_log if surface.startswith(prefix))

    def _bump(self, surface: str, steps_executed: int) -> None:
        self.calls_made += 1
        self.call_log.append((surface, steps_executed))

    def _usage(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens_per_call,
            "completion_tokens": self.completion_tokens_per_call,
        }

    # ------------------------------------------------------------------
    # program-state derivation (stateless across calls: read from the ledger)

    def _step_done(self, index: int) -> bool:
        return any(r.ok for r in self.world.ledger.calls_for(self.spec.steps[index]))

    def _first_incomplete_step(self) -> int | None:
        for index in range(len(self.spec.steps)):
            if not self._step_done(index):
                return index
        return None

    def _dead_end(self, records: list[Any]) -> bool:
        return bool(records) and all(r.result.startswith(UNKNOWN_KEY_PREFIX) for r in records)

    def _dead_end_reached(self) -> bool:
        """A lookup step recorded only unknown-key failures: never retried."""
        for step in self.spec.steps:
            if step.tool != "lookup":
                continue
            if self._dead_end(self.world.ledger.calls_for(step)):
                return True
        return False

    async def _run_steps(self, indexes: tuple[int, ...]) -> int:
        """Execute the named program steps; return how many steps ran.

        Competent rules, identical in every arm: retry an injected transient
        error once, never retry a true dead end, stop the program at one.
        """
        executed = 0
        for index in indexes:
            step = self.spec.steps[index]
            if self._step_done(index):
                continue
            if self._dead_end(self.world.ledger.calls_for(step)):
                return executed
            executed += 1
            outcome = await self.world.execute(step.tool, step.args)
            if outcome.startswith(TRANSIENT_ERROR_PREFIX):
                outcome = await self.world.execute(step.tool, step.args)
        return executed

    # ------------------------------------------------------------------
    # surfaces

    async def graph_llm_call(
        self,
        messages: list[dict[str, Any]],
        model: str = "bench-model",
        temperature: float | None = None,
        **_extra: Any,
    ) -> tuple[str, dict[str, int]]:
        """``GraphRun`` surface: role-detected from the graph's system prompt."""
        if _marker(messages, _INLINE_MARKER):
            return await self._inline_turn(messages)
        if _marker(messages, _PLANNER_MARKER):
            return self._planner_turn()
        if _marker(messages, _SPECIALIST_MARKER):
            return await self._specialist_turn(messages)
        if _marker(messages, _AGGREGATOR_MARKER):
            return await self._aggregator_turn(messages)
        raise AssertionError(f"policy could not detect a graph role in: {messages!r}")

    async def _inline_turn(self, messages: list[dict[str, Any]]) -> tuple[str, dict[str, int]]:
        """The inline arm: one capable agent runs the whole program itself."""
        assignment = _inline_assignment(messages)
        if not assignment:
            assignment = tuple(range(len(self.spec.steps)))
        if self._dead_end_reached():
            self._bump("inline", 0)
            return self._with_usage(json.dumps(self._code_output(self.spec.expected_answer)))
        executed = await self._run_steps(assignment)
        self._bump("inline", executed)
        return self._with_usage(
            json.dumps(self._code_output(f"answer: {self.spec.expected_answer}"))
        )

    def _planner_turn(self) -> tuple[str, dict[str, int]]:
        """The delegate arm's planner: zero program steps, one plan artifact."""
        self._bump("planner", 0)
        plan = {
            "summary": self.spec.question,
            "subtasks": [
                {"title": f"step {i + 1}", "description": step.describe(), "file_paths": []}
                for i, step in enumerate(self.spec.steps)
            ],
            "estimated_files": [],
        }
        return self._with_usage(json.dumps(plan))

    async def _specialist_turn(self, messages: list[dict[str, Any]]) -> tuple[str, dict[str, int]]:
        """One specialist: run exactly the subtasks its prompt assigns."""
        assignment = _specialist_assignment(messages)
        if assignment is None:
            raise AssertionError("specialist prompt did not declare an assignment")
        executed = await self._run_steps(assignment)
        self._bump(f"specialist:{assignment}", executed)
        answers = {
            self.spec.steps[i].describe(): r.result
            for i in assignment
            for r in self.world.ledger.calls_for(self.spec.steps[i])
            if r.ok
        }
        payload = {
            "capability": "specialist_execution",
            "summary": f"executed {executed} assigned subtasks; answers={answers}",
            "result": answers,
            "source": "llm",
        }
        return self._with_usage(json.dumps(payload))

    async def _aggregator_turn(self, messages: list[dict[str, Any]]) -> tuple[str, dict[str, int]]:
        """The delegate arm's aggregator: fold specialist results and submit.

        Normal goals: the aggregation subtasks (combine/submit) are real
        program steps. Dead ends: the aggregator reports infeasibility and
        executes nothing -- a coordination-only turn on a goal that should
        never have been delegated.
        """
        tail_indexes = tuple(
            index for index, step in enumerate(self.spec.steps) if step.tool != "lookup"
        )
        if self._dead_end_reached():
            self._bump("aggregate", 0)
            payload = {
                "capability": "aggregate",
                "summary": self.spec.expected_answer,
                "result": {"delegated": False, "reason": "dead end"},
                "source": "llm",
            }
            return self._with_usage(json.dumps(payload))
        executed = await self._run_steps(tail_indexes)
        self._bump("aggregate", executed)
        payload = {
            "capability": "aggregate",
            "summary": f"submitted: {self.spec.expected_answer}",
            "result": {"submitted": self.spec.expected_answer},
            "source": "llm",
        }
        return self._with_usage(json.dumps(payload))

    def _code_output(self, description: str) -> dict[str, Any]:
        return {"files_changed": [], "description": description, "tests_added": False}

    def _with_usage(self, text: str) -> tuple[str, dict[str, int]]:
        return text, {
            "prompt_tokens": self.prompt_tokens_per_call,
            "completion_tokens": self.completion_tokens_per_call,
        }
