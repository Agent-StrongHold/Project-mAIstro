"""The Builder loop (`maistro.builders.builder_loop`).

Every test drives the real loop over a real git working copy in a temporary
folder. Only the model is scripted.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from maistro.builders.builder_loop import (
    BUILDER_TOOLS,
    WORKER_TOOLS,
    Builder,
    BuilderBrief,
    BuilderLimits,
    BuilderResult,
    BuilderTodo,
    BuilderToolGuard,
)
from maistro.builders.folder_sandbox import FolderSandbox
from maistro.builders.vcs_git import GitVersionControl, GitWorkingCopy
from maistro.protocols.llm import LLMClient

Answer = dict[str, Any]
Step = Answer | BaseException | Callable[[list[dict[str, Any]]], Awaitable[Answer]]


def say(text: str, *, prompt_tokens: int = 0, completion_tokens: int = 0) -> Answer:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }


def calls(*tool_calls: tuple[str, Any]) -> Answer:
    """One model answer carrying tool calls; arguments are JSON-encoded unless a string."""
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call-{index}",
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": args if isinstance(args, str) else json.dumps(args),
                            },
                        }
                        for index, (name, args) in enumerate(tool_calls)
                    ],
                }
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def call(name: str, **args: Any) -> Answer:
    return calls((name, args))


class ScriptedModel:
    """Answers the Builder from one queue and each subagent from a queue keyed by its task."""

    def __init__(self, *builder: Step, workers: Mapping[str, list[Step]] | None = None) -> None:
        self._builder = list(builder)
        self._workers = {key: list(steps) for key, steps in (workers or {}).items()}
        self.requests: list[dict[str, Any]] = []

    async def complete(
        self,
        messages: list[dict[str, Any]],
        model: str,
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
        stream: bool = False,
        max_tokens: int | None = None,
        temperature: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Answer:
        self.requests.append(
            {
                "messages": [dict(message) for message in messages],
                "model": model,
                "tools": [tool["function"]["name"] for tool in tools or []],
                "max_tokens": max_tokens,
            }
        )
        queue = self._queue(messages)
        step = queue.pop(0) if queue else say("still thinking")
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            return await step(messages)
        return step

    def stream(self, messages: list[dict[str, Any]], model: str, **kwargs: Any) -> Any:
        raise NotImplementedError

    def _queue(self, messages: list[dict[str, Any]]) -> list[Step]:
        if messages[0]["content"].startswith("You are the Builder"):
            return self._builder
        task = messages[1]["content"]
        return next(steps for key, steps in self._workers.items() if key in task)

    def tool_results(self) -> list[str]:
        """Every tool result the Builder itself has been shown, in order."""
        last = [r for r in self.requests if r["messages"][0]["content"].startswith("You are the B")]
        return [m["content"] for m in last[-1]["messages"] if m["role"] == "tool"]


@pytest.fixture
def copy(tmp_path: Path) -> GitWorkingCopy:
    return GitVersionControl().create(tmp_path / "work")


def builder_for(copy: GitWorkingCopy, model: ScriptedModel, **options: Any) -> Builder:
    options.setdefault("allowed_tools", BUILDER_TOOLS)
    return Builder(llm=model, files=FolderSandbox(copy), working_copy=copy, **options)


BRIEF = BuilderBrief(prompt="Add a greeting module.", model="model-a")


def test_the_scripted_model_is_an_llm_client() -> None:
    assert isinstance(ScriptedModel(), LLMClient)


# -- the whole job -----------------------------------------------------------


async def test_it_writes_commits_reports_completes_its_todo_and_finishes(
    copy: GitWorkingCopy,
) -> None:
    model = ScriptedModel(
        call("write_file", path="greet.py", content="def greet():\n    return 'hi'\n"),
        calls(("commit", {"message": "Add greet"}), ("complete_todo", {"todo_id": "t1"})),
        call("report", message="The greeting module is in."),
        call("finish", summary="Added greet.py."),
    )
    heard: list[str] = []
    brief = BuilderBrief(
        prompt="Add a greeting module.",
        model="model-a",
        todos=(BuilderTodo(todo_id="t1", title="Write greet.py"),),
    )

    result = await builder_for(copy, model, on_report=heard.append).run(brief)

    assert isinstance(result, BuilderResult)
    assert result.finished is True
    assert result.stop_reason == "finished"
    assert result.summary == "Added greet.py."
    assert result.todos == (BuilderTodo(todo_id="t1", title="Write greet.py", done=True),)
    assert result.reports == ("The greeting module is in.",)
    assert heard == ["The greeting module is in."]
    assert [revision.summary for revision in result.revisions] == ["Add greet"]
    assert copy.log() == result.revisions
    assert copy.status() == ""
    assert (copy.root / "greet.py").read_text() == "def greet():\n    return 'hi'\n"
    assert result.model_calls == 4
    assert (result.prompt_tokens, result.completion_tokens) == (40, 20)
    assert {request["model"] for request in model.requests} == {"model-a"}
    assert model.requests[0]["tools"] == list(BUILDER_TOOLS)


async def test_the_brief_reaches_the_model_in_full(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(call("finish", summary="Nothing to do."))
    brief = BuilderBrief(
        prompt="Fix the parser.",
        model="model-a",
        goals=("Parser handles empty input",),
        todos=(
            BuilderTodo(todo_id="t1", title="Reproduce", done=True),
            BuilderTodo(todo_id="t2", title="Fix", done=True),
        ),
        context_files=(("notes.md", "The bug is in tokenise()."),),
        repo_context="Python package, pytest.",
        preferences="Small commits.",
    )

    await builder_for(copy, model).run(brief)

    system, user = model.requests[0]["messages"]
    assert system["role"] == "system"
    assert system["content"].startswith("You are the Builder")
    assert user["role"] == "user"
    for expected in (
        "# Task from the persistent agent\nFix the parser.",
        "# Goals\n- Parser handles empty input",
        "# Todos\n- [x] t1: Reproduce\n- [x] t2: Fix",
        "# How the user likes work done\nSmall commits.",
        "# What is known about the repository so far\nPython package, pytest.",
        "# Context file: notes.md\nThe bug is in tokenise().",
    ):
        assert expected in user["content"]


async def test_a_bare_brief_has_only_the_task(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(call("finish", summary="Done."))

    await builder_for(copy, model).run(BRIEF)

    assert model.requests[0]["messages"][1]["content"] == (
        "# Task from the persistent agent\nAdd a greeting module."
    )


# -- finishing ---------------------------------------------------------------


async def test_finish_is_refused_while_a_todo_is_open(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        call("finish", summary="Done early."),
        call("add_todo", title="Write the tests"),
        call("finish", summary="Still early."),
        calls(("complete_todo", {"todo_id": "t1"}), ("complete_todo", {"todo_id": "todo-2"})),
        call("finish", summary="Now done."),
    )
    brief = BuilderBrief(
        prompt="p", model="model-a", todos=(BuilderTodo(todo_id="t1", title="Write the code"),)
    )

    result = await builder_for(copy, model).run(brief)

    assert result.finished is True
    assert result.summary == "Now done."
    assert model.tool_results() == [
        "[refused] 1 todo(s) still open: t1: Write the code",
        "added todo-2",
        "[refused] 2 todo(s) still open: t1: Write the code; todo-2: Write the tests",
        "completed t1",
        "completed todo-2",
    ]
    assert result.todos == (
        BuilderTodo(todo_id="t1", title="Write the code", done=True),
        BuilderTodo(todo_id="todo-2", title="Write the tests", done=True),
    )


async def test_finish_is_refused_while_work_is_uncommitted(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        call("write_file", path="a.txt", content="a\n"),
        call("finish", summary="Forgot to commit."),
        call("commit", message="Add a"),
        call("finish", summary="Committed."),
    )

    result = await builder_for(copy, model).run(BRIEF)

    assert result.summary == "Committed."
    assert model.tool_results()[1] == (
        "[refused] there are uncommitted changes; commit them before finishing"
    )
    assert len(result.revisions) == 1


async def test_a_builder_that_may_not_commit_can_finish_with_changes(
    copy: GitWorkingCopy,
) -> None:
    model = ScriptedModel(
        call("write_file", path="a.txt", content="a\n"),
        call("finish", summary="Left for review."),
    )
    without_commit = [tool for tool in BUILDER_TOOLS if tool != "commit"]

    result = await builder_for(copy, model, allowed_tools=without_commit).run(BRIEF)

    assert result.finished is True
    assert result.revisions == ()
    assert copy.status() != ""


async def test_an_answer_without_a_tool_call_is_nudged_not_taken_as_done(
    copy: GitWorkingCopy,
) -> None:
    model = ScriptedModel(say("I think that's everything."), call("finish", summary="Done."))

    result = await builder_for(copy, model).run(BRIEF)

    assert result.finished is True
    nudge = model.requests[1]["messages"][-1]
    assert nudge["role"] == "user"
    assert "call finish" in nudge["content"]


# -- hard stops --------------------------------------------------------------


async def test_it_stops_when_its_steps_run_out(copy: GitWorkingCopy) -> None:
    model = ScriptedModel()

    result = await builder_for(copy, model, limits=BuilderLimits(max_steps=3)).run(BRIEF)

    assert result.finished is False
    assert result.summary == ""
    assert result.stop_reason == "step budget exhausted"
    assert result.model_calls == 3


async def test_it_stops_when_its_time_runs_out(copy: GitWorkingCopy) -> None:
    now = iter([0.0, 10.0, 61.0])
    model = ScriptedModel(call("status"), call("status"))

    result = await builder_for(
        copy, model, limits=BuilderLimits(max_runtime_s=60.0), clock=lambda: next(now)
    ).run(BRIEF)

    assert result.stop_reason == "runtime budget exhausted"
    assert result.model_calls == 1


async def test_it_stops_when_its_model_calls_run_out(copy: GitWorkingCopy) -> None:
    result = await builder_for(copy, ScriptedModel(), limits=BuilderLimits(max_model_calls=2)).run(
        BRIEF
    )

    assert result.stop_reason == "model-call budget exhausted"
    assert result.model_calls == 2


async def test_it_stops_when_its_tokens_run_out(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        say("a", prompt_tokens=60, completion_tokens=30),
        say("b", prompt_tokens=5, completion_tokens=5),
        say("c"),
    )

    result = await builder_for(copy, model, limits=BuilderLimits(max_total_tokens=100)).run(BRIEF)

    assert result.stop_reason == "token budget exhausted"
    assert result.model_calls == 2
    assert (result.prompt_tokens, result.completion_tokens) == (65, 35)


async def test_it_stops_when_the_model_repeats_one_call(copy: GitWorkingCopy) -> None:
    same = call("read_file", path="missing.txt")
    model = ScriptedModel(same, same, same, same, call("finish", summary="never reached"))

    result = await builder_for(copy, model).run(BRIEF)

    assert result.finished is False
    assert result.stop_reason == "builder repeated the same read_file call 4 times"
    assert result.model_calls == 4


async def test_a_different_call_in_between_resets_the_repeat_count(
    copy: GitWorkingCopy,
) -> None:
    same = call("status")
    model = ScriptedModel(
        same, same, same, call("diff"), same, same, same, call("finish", summary="Done.")
    )

    result = await builder_for(copy, model).run(BRIEF)

    assert result.finished is True


async def test_it_stops_when_the_model_returns_nothing(copy: GitWorkingCopy) -> None:
    result = await builder_for(copy, ScriptedModel({"choices": []})).run(BRIEF)

    assert result.stop_reason == "the model returned no answer"


async def test_a_model_failure_is_the_callers_to_handle(copy: GitWorkingCopy) -> None:
    with pytest.raises(ConnectionError, match="provider down"):
        await builder_for(copy, ScriptedModel(ConnectionError("provider down"))).run(BRIEF)


# -- what a call may do ------------------------------------------------------


async def test_a_tool_that_was_not_granted_does_not_run(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        call("write_file", path="a.txt", content="a\n"),
        call("delete_everything"),
        call("finish", summary="Done."),
    )
    granted = [tool for tool in BUILDER_TOOLS if tool != "write_file"]

    result = await builder_for(copy, model, allowed_tools=granted).run(BRIEF)

    assert model.tool_results() == [
        "[refused] 'write_file' is not a tool this agent has been granted",
        "[refused] 'delete_everything' is not a tool this agent has been granted",
    ]
    assert not (copy.root / "a.txt").exists()
    assert "write_file" not in model.requests[0]["tools"]
    assert result.finished is True


class _Guard:
    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, Any]]] = []

    async def before(self, tool: str, args: Mapping[str, Any]) -> str | None:
        self.asked.append((tool, dict(args)))
        if tool == "write_file" and str(args["path"]).endswith(".env"):
            return "secrets files are off limits"
        return None

    async def after(self, tool: str, result: str) -> str:
        return result.replace("hunter2", "[removed]")


async def test_the_guard_can_refuse_a_call_and_clean_a_result(copy: GitWorkingCopy) -> None:
    guard = _Guard()
    assert isinstance(guard, BuilderToolGuard)
    (copy.root / "notes.txt").write_text("password: hunter2\n")
    model = ScriptedModel(
        call("write_file", path=".env", content="KEY=1\n"),
        call("read_file", path="notes.txt"),
        calls(("commit", {"message": "notes"}), ("finish", {"summary": "Done."})),
    )

    await builder_for(copy, model, guard=guard).run(BRIEF)

    assert model.tool_results()[:2] == [
        "[refused] secrets files are off limits",
        "password: [removed]\n",
    ]
    assert not (copy.root / ".env").exists()
    assert guard.asked[0] == ("write_file", {"path": ".env", "content": "KEY=1\n"})


async def test_bad_calls_come_back_as_errors_and_change_nothing(
    copy: GitWorkingCopy, tmp_path: Path
) -> None:
    model = ScriptedModel(
        calls(
            ("read_file", "{not json"),
            ("read_file", ""),
            ("read_file", "[1, 2]"),
            ("read_file", {}),
            ("write_file", {"path": "../outside.txt", "content": "x"}),
            ("write_file", {"path": ".git/config", "content": "x"}),
            ("edit_file", {"path": "missing.txt", "old_string": "a", "new_string": "b"}),
            ("search", {"pattern": "x", "glob": 3}),
            ("complete_todo", {"todo_id": "nope"}),
            ("run_command", {"argv": "ls"}),
            ("run_command", {"argv": ["ls"], "timeout": 0}),
            ("run_command", {"argv": ["sudo", "ls"]}),
            ("commit", {"message": "  "}),
        ),
        call("finish", summary="Done."),
    )

    result = await builder_for(copy, model).run(BRIEF)

    results = model.tool_results()
    assert results[0] == "[tool error] could not decode arguments for read_file: invalid_json"
    assert results[1] == "[tool error] could not decode arguments for read_file: truncated"
    assert results[2] == "[tool error] could not decode arguments for read_file: schema_mismatch"
    assert results[3] == "[tool error] path must be a non-empty string"
    assert "escapes the Builder's folder" in results[4]
    assert "version-control folder" in results[5]
    assert results[6].startswith("[tool error]")
    assert results[7] == "[tool error] glob must be a string"
    assert results[8] == "[tool error] there is no todo 'nope'"
    assert results[9] == "[tool error] argv must be a non-empty list of strings"
    assert results[10] == "[tool error] timeout must be a positive whole number of seconds"
    assert results[11].startswith("[tool error] Blocked command")
    assert results[12] == "[tool error] message must be a non-empty string"
    assert not (tmp_path / "outside.txt").exists()
    assert copy.status() == ""
    assert result.finished is True


async def test_the_folder_tools_show_the_model_what_is_there(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        calls(("list_files", {}), ("search", {"pattern": "x"}), ("status", {}), ("diff", {})),
        call("write_file", path="src/a.txt", content="first\n"),
        calls(("commit", {"message": "first"}), ("commit", {"message": "again"})),
        call("edit_file", path="src/a.txt", old_string="first", new_string="second"),
        calls(
            ("list_files", {"glob": "**/*.txt"}),
            ("search", {"pattern": "second"}),
            ("status", {}),
            ("diff", {}),
            ("run_command", {"argv": ["cat", "src/a.txt"]}),
            ("read_file", {"path": "src/a.txt"}),
        ),
        calls(("commit", {"message": "second"}), ("finish", {"summary": "Done."})),
    )

    result = await builder_for(copy, model).run(BRIEF)

    results = model.tool_results()
    assert results[:4] == [
        "(the folder is empty)",
        "(no file contains that text)",
        "(nothing changed since the last commit)",
        "(nothing changed since the last commit)",
    ]
    assert results[4] == "wrote src/a.txt"
    assert results[5].startswith("committed ")
    assert results[5].endswith(": first")
    assert results[6] == "nothing to commit"
    assert results[7] == "edited src/a.txt (1 replacement)"
    assert results[8] == "src/a.txt"
    assert results[9] == "src/a.txt"
    assert results[10] == " M src/a.txt\n"
    assert "-first" in results[11]
    assert "+second" in results[11]
    assert results[12] == "second\n"
    assert results[13] == "second\n"
    assert [revision.summary for revision in result.revisions] == ["first", "second"]


async def test_a_long_result_is_cut_and_says_so(copy: GitWorkingCopy) -> None:
    (copy.root / "big.txt").write_text("x" * 50)
    model = ScriptedModel(call("read_file", path="big.txt"))

    await builder_for(copy, model, limits=BuilderLimits(max_steps=2, max_output_chars=20)).run(
        BRIEF
    )

    assert model.tool_results() == [f"{'x' * 20}\n[cut: 30 more characters]"]


async def test_a_command_timeout_is_capped(copy: GitWorkingCopy) -> None:
    seen: list[int] = []
    files = FolderSandbox(copy)

    def run_argv(argv: list[str], *, timeout: int = 120) -> str:
        seen.append(timeout)
        return "ok"

    files.run_argv = run_argv  # type: ignore[method-assign]
    model = ScriptedModel(
        calls(
            ("run_command", {"argv": ["true"]}),
            ("run_command", {"argv": ["true"], "timeout": 30}),
            ("run_command", {"argv": ["true"], "timeout": 99_999}),
        ),
        call("finish", summary="Done."),
    )

    await Builder(llm=model, files=files, working_copy=copy, allowed_tools=BUILDER_TOOLS).run(BRIEF)

    assert seen == [120, 30, 600]


# -- the record --------------------------------------------------------------


async def test_every_call_is_recorded_intent_first(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        call("write_file", path="a.txt", content="a\n"),
        call("read_file", path="missing.txt"),
        call("nope"),
        call("read_file"),
        calls(("read_file", "{bad")),
    )

    result = await builder_for(
        copy, model, attempt_id="attempt-7", limits=BuilderLimits(max_steps=5)
    ).run(BRIEF)

    events = [(event["op"], event["payload"]) for event in result.events]
    assert [event["step"] for event in result.events] == list(range(1, len(events) + 1))
    assert {event["attempt_id"] for event in result.events} == {"attempt-7"}
    assert [op for op, _ in events] == [
        "permission.check",
        "tool.intent.log",
        "tool.execute",
        "result.serialize",
        "permission.check",
        "tool.intent.log",
        "tool.execute",
        "result.serialize",
        "permission.check",
        "permission.check",
        "tool.intent.log",
        "tool.execute",
        "result.serialize",
        "error.requery",
    ]
    assert events[0][1] == {"role": "builder", "tool": "write_file", "allowed": True}
    assert events[1][1]["tool"] == "write_file"
    assert len(events[1][1]["args_digest"]) == 16
    assert events[3][1] == {"role": "builder", "tool": "write_file", "ok": True}
    assert events[7][1] == {"role": "builder", "tool": "read_file", "ok": False}
    assert events[8][1] == {"role": "builder", "tool": "nope", "allowed": False}
    assert events[13][1] == {"role": "builder", "tool": "read_file", "error_code": "invalid_json"}
    json.dumps(result.events)


# -- subagents ---------------------------------------------------------------


async def test_a_subagent_does_one_task_and_answers_the_builder(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        call(
            "spawn_subagent",
            prompt="WRITE-DOCS: write the README",
            context="The project is called Greeter.",
            model="model-small",
        ),
        calls(("commit", {"message": "Add README"}), ("finish", {"summary": "Docs written."})),
        workers={
            "WRITE-DOCS": [
                call("write_file", path="README.md", content="# Greeter\n"),
                calls(
                    ("commit", {"message": "sneaky"}),
                    ("finish", {"summary": "sneaky"}),
                    ("spawn_subagent", {"prompt": "more"}),
                ),
                say("README.md written."),
            ]
        },
    )

    result = await builder_for(copy, model).run(BRIEF)

    assert result.finished is True
    assert result.summary == "Docs written."
    assert model.tool_results()[0] == "README.md written."
    assert (copy.root / "README.md").read_text() == "# Greeter\n"
    assert [revision.summary for revision in result.revisions] == ["Add README"]

    worker_requests = [r for r in model.requests if r["model"] == "model-small"]
    assert len(worker_requests) == 3
    system, task = worker_requests[0]["messages"]
    assert system["content"].startswith("You are a subagent of the Builder")
    assert task["content"] == (
        "WRITE-DOCS: write the README\n\n# Context\nThe project is called Greeter."
    )
    assert worker_requests[0]["tools"] == list(WORKER_TOOLS)
    refused = [m["content"] for m in worker_requests[2]["messages"] if m["role"] == "tool"][1:]
    assert refused == [
        "[refused] 'commit' is not a tool this agent has been granted",
        "[refused] 'finish' is not a tool this agent has been granted",
        "[refused] 'spawn_subagent' is not a tool this agent has been granted",
    ]
    labels = {event["payload"]["role"] for event in result.events}
    assert labels == {"builder", "subagent#1"}


async def test_a_subagent_uses_the_builders_model_unless_told_otherwise(
    copy: GitWorkingCopy,
) -> None:
    model = ScriptedModel(
        call("spawn_subagent", prompt="TASK-ONE"),
        call("finish", summary="Done."),
        workers={"TASK-ONE": [say("done")]},
    )

    await builder_for(copy, model).run(BRIEF)

    assert [request["model"] for request in model.requests] == ["model-a", "model-a", "model-a"]
    assert model.requests[1]["messages"][1]["content"] == "TASK-ONE"


async def test_a_subagent_cannot_be_given_a_model_outside_the_allowed_set(
    copy: GitWorkingCopy,
) -> None:
    model = ScriptedModel(
        call("spawn_subagent", prompt="TASK-ONE", model="model-forbidden"),
        call(
            "spawn_graph",
            nodes=[{"id": "a", "prompt": "TASK-ONE", "model": "model-forbidden"}],
        ),
        call("spawn_subagent", prompt="TASK-ONE", model="model-b"),
        call("finish", summary="Done."),
        workers={"TASK-ONE": [say("done")]},
    )

    await builder_for(copy, model, allowed_models=("model-a", "model-b")).run(BRIEF)

    assert model.tool_results() == [
        "[tool error] model 'model-forbidden' is not one this Builder may use",
        "[tool error] model 'model-forbidden' is not one this Builder may use",
        "done",
    ]
    assert "model-forbidden" not in {request["model"] for request in model.requests}


async def test_a_subagent_that_never_answers_is_stopped(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        call("spawn_subagent", prompt="TASK-LOOP"),
        call("finish", summary="Done."),
        workers={"TASK-LOOP": [call("list_files"), call("status"), call("diff"), say("too late")]},
    )

    result = await builder_for(copy, model, limits=BuilderLimits(max_subagent_steps=3)).run(BRIEF)

    assert model.tool_results() == ["[stopped] the subagent used all its steps without answering"]
    assert result.finished is True


async def test_a_subagent_going_in_circles_stops_the_whole_run(copy: GitWorkingCopy) -> None:
    same = call("status")
    model = ScriptedModel(
        call("spawn_subagent", prompt="TASK-LOOP"),
        workers={"TASK-LOOP": [same, same, same, same]},
    )

    result = await builder_for(copy, model).run(BRIEF)

    assert result.finished is False
    assert result.stop_reason == "subagent#1 repeated the same status call 4 times"


# -- graphs ------------------------------------------------------------------


async def test_a_graph_runs_independent_nodes_together_and_feeds_dependants(
    copy: GitWorkingCopy,
) -> None:
    b_started = asyncio.Event()

    async def a_waits_for_b(messages: list[dict[str, Any]]) -> Answer:
        # Only answers once B is under way: passes only if A and B overlap.
        await asyncio.wait_for(b_started.wait(), timeout=5)
        return say("A: the API is in api.py")

    async def b_starts(messages: list[dict[str, Any]]) -> Answer:
        b_started.set()
        return say("B: the tests are in test_api.py")

    model = ScriptedModel(
        call(
            "spawn_graph",
            nodes=[
                {"id": "api", "prompt": "TASK-A"},
                {"id": "tests", "prompt": "TASK-B", "model": "model-small"},
                {
                    "id": "docs",
                    "prompt": "TASK-C",
                    "context": "Keep it short.",
                    "depends_on": ["api", "tests"],
                },
            ],
        ),
        call("finish", summary="Graph done."),
        workers={
            "TASK-A": [a_waits_for_b],
            "TASK-B": [b_starts],
            "TASK-C": [call("write_file", path="DOCS.md", content="docs\n"), say("C: documented")],
        },
    )
    without_commit = [tool for tool in BUILDER_TOOLS if tool != "commit"]

    result = await builder_for(copy, model, allowed_tools=without_commit).run(BRIEF)

    assert result.finished is True
    assert json.loads(model.tool_results()[0]) == {
        "api": "A: the API is in api.py",
        "tests": "B: the tests are in test_api.py",
        "docs": "C: documented",
    }
    docs_task = next(
        r["messages"][1]["content"]
        for r in model.requests
        if "TASK-C" in r["messages"][1]["content"]
    )
    assert docs_task == (
        "TASK-C\n\n# Context\nKeep it short.\n\n"
        "## Result of api\nA: the API is in api.py\n\n"
        "## Result of tests\nB: the tests are in test_api.py"
    )
    models = {r["messages"][1]["content"]: r["model"] for r in model.requests[1:4]}
    assert models["TASK-A"] == "model-a"
    assert models["TASK-B"] == "model-small"
    labels = {event["payload"]["role"] for event in result.events}
    assert "graph:docs#3" in labels
    assert (copy.root / "DOCS.md").read_text() == "docs\n"


@pytest.mark.parametrize(
    ("nodes", "error"),
    [
        (None, "nodes must be a non-empty list"),
        ([], "nodes must be a non-empty list"),
        (["a"], "each node must be an object"),
        ([{"id": "a"}], "prompt must be a non-empty string"),
        ([{"prompt": "p"}], "id must be a non-empty string"),
        ([{"id": "a", "prompt": "p", "depends_on": "b"}], "depends_on must be a list of node ids"),
        ([{"id": "a", "prompt": "p", "context": 1}], "context must be a string"),
        (
            [{"id": "a", "prompt": "p"}, {"id": "a", "prompt": "q"}],
            "node id 'a' is used twice",
        ),
        (
            [{"id": "a", "prompt": "p", "depends_on": ["z"]}],
            "node 'a' depends on unknown node(s) ['z']",
        ),
        (
            [
                {"id": "a", "prompt": "p", "depends_on": ["b"]},
                {"id": "b", "prompt": "q", "depends_on": ["a"]},
            ],
            "the graph has a cycle; a node cannot depend on itself",
        ),
        (
            [{"id": str(n), "prompt": "p"} for n in range(3)],
            "a graph may have at most 2 nodes, not 3",
        ),
    ],
)
async def test_a_malformed_graph_runs_no_node(copy: GitWorkingCopy, nodes: Any, error: str) -> None:
    model = ScriptedModel(call("spawn_graph", nodes=nodes), call("finish", summary="Done."))

    result = await builder_for(copy, model, limits=BuilderLimits(max_graph_nodes=2)).run(BRIEF)

    assert model.tool_results() == [f"[tool error] {error}"]
    assert result.model_calls == 2


async def test_a_hard_stop_in_one_node_ends_the_run_and_cancels_its_siblings(
    copy: GitWorkingCopy,
) -> None:
    sibling_cancelled = asyncio.Event()

    async def sibling(messages: list[dict[str, Any]]) -> Answer:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            sibling_cancelled.set()
            raise
        return say("never")

    same = call("status")
    model = ScriptedModel(
        call(
            "spawn_graph",
            nodes=[{"id": "slow", "prompt": "TASK-SLOW"}, {"id": "loop", "prompt": "TASK-LOOP"}],
        ),
        workers={"TASK-SLOW": [sibling], "TASK-LOOP": [same, same, same, same]},
    )

    result = await builder_for(copy, model).run(BRIEF)

    assert result.finished is False
    assert result.stop_reason == "graph:loop#2 repeated the same status call 4 times"
    assert sibling_cancelled.is_set()


async def test_a_model_failure_inside_a_graph_surfaces_as_itself(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        call("spawn_graph", nodes=[{"id": "a", "prompt": "TASK-A"}]),
        workers={"TASK-A": [ConnectionError("provider down")]},
    )

    with pytest.raises(ConnectionError, match="provider down"):
        await builder_for(copy, model).run(BRIEF)


@pytest.mark.parametrize("failure", [ConnectionError("provider down"), ValueError("bad request")])
async def test_a_model_failure_inside_a_subagent_is_not_shown_as_a_failed_tool(
    copy: GitWorkingCopy, failure: Exception
) -> None:
    model = ScriptedModel(
        call("spawn_subagent", prompt="TASK-A"),
        call("finish", summary="never reached"),
        workers={"TASK-A": [failure]},
    )

    with pytest.raises(type(failure)) as raised:
        await builder_for(copy, model).run(BRIEF)

    assert raised.value is failure
    assert len(model.requests) == 2


async def test_a_new_todo_never_takes_an_id_the_brief_already_used(copy: GitWorkingCopy) -> None:
    model = ScriptedModel(
        calls(("add_todo", {"title": "Extra"}), ("report", {"message": "Found more work."})),
        calls(("complete_todo", {"todo_id": "todo-2"}), ("complete_todo", {"todo_id": "todo-3"})),
        call("finish", summary="Done."),
    )
    brief = BuilderBrief(
        prompt="p", model="model-a", todos=(BuilderTodo(todo_id="todo-2", title="Given"),)
    )

    result = await builder_for(copy, model).run(brief)

    assert [todo.todo_id for todo in result.todos] == ["todo-2", "todo-3"]
    assert result.todos[1].title == "Extra"
    assert result.reports == ("Found more work.",)
    assert result.finished is True


async def test_each_worker_runs_in_its_own_task_and_is_announced_there(
    copy: GitWorkingCopy,
) -> None:
    current_agent: contextvars.ContextVar[str] = contextvars.ContextVar("agent", default="builder")
    seen_by_model: list[tuple[str, str]] = []

    async def note(messages: list[dict[str, Any]]) -> Answer:
        seen_by_model.append((messages[1]["content"], current_agent.get()))
        return say("done")

    model = ScriptedModel(
        call("spawn_subagent", prompt="TASK-ONE"),
        call(
            "spawn_graph", nodes=[{"id": "a", "prompt": "TASK-A"}, {"id": "b", "prompt": "TASK-B"}]
        ),
        note,
        call("finish", summary="Done."),
        workers={"TASK-ONE": [note], "TASK-A": [note], "TASK-B": [note]},
    )
    started: list[str] = []

    def on_worker_start(label: str) -> None:
        started.append(label)
        current_agent.set(label)

    await builder_for(copy, model, on_worker_start=on_worker_start).run(BRIEF)

    assert started == ["subagent#1", "graph:a#2", "graph:b#3"]
    assert sorted(seen_by_model[:3]) == [
        ("TASK-A", "graph:a#2"),
        ("TASK-B", "graph:b#3"),
        ("TASK-ONE", "subagent#1"),
    ]
    # What a worker set in its own task never leaks back into the Builder's.
    assert seen_by_model[3][1] == "builder"
