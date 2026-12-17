"""Behavioral and property-based tests for Slice 1B attempt retrospectives."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from maistro.builders.dag import BuildersDAG, StageSpec, run_builders_dag, verdict_gate
from maistro.builders.graph import RunContext
from maistro.builders.graph_executor import DispatchResult
from maistro.builders.interactive import CanonicalInteractiveTurnExecutor
from maistro.builders.retro import (
    ATTEMPT_RETRO_EVIDENCE_KEY,
    AttemptRetro,
    dedupe_retros,
    mine_attempt_retro,
    parse_attempt_retro,
    render_prior_attempts_context,
    retro_telemetry_counts,
)
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    InMemoryGraphContinuationStore,
)
from maistro.graph.types import AgentRole
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.store import InMemoryRunStore

# ── parse_attempt_retro ──────────────────────────────────────────────────────


@pytest.mark.ac("SPEC-121626-52fd/AC-5")
def test_parse_attempt_retro_markdown_variants_and_empty_returns_none() -> None:
    markdown = """
    Some preamble before retro.

    ## What I tried
    - Updated verifier parser
    - Ran pytest on builders

    ### What worked
    1. Tree digest check passed

    **What didn't:**
    * Duplicate marker edge case failed

    What might work next: Add Hypothesis fuzz test for duplicate markers

    ## Unrelated Section
    - Should not be captured
    """
    retro = parse_attempt_retro(
        markdown,
        run_id="run-1",
        attempt_id="att-1",
        outcome="needs_repair",
        files_changed=["src/a.py", "src/a.py", "src/b.py"],
    )
    assert retro is not None
    assert retro.source == "agent"
    assert retro.what_tried == ("Updated verifier parser", "Ran pytest on builders")
    assert retro.what_worked == ("Tree digest check passed",)
    assert retro.what_didnt == ("Duplicate marker edge case failed",)
    assert retro.what_next == ("Add Hypothesis fuzz test for duplicate markers",)
    assert retro.files_changed == ("src/a.py", "src/b.py")

    # Round-trip through canonical Attempt evidence dict.
    ev = retro.to_evidence_dict()
    restored = AttemptRetro.from_evidence_dict(ev)
    assert restored == retro

    # Non-retro prose returns None.
    assert (
        parse_attempt_retro("Just normal output.", run_id="run-1", attempt_id="att-2", outcome="ok")
        is None
    )

    # Empty headings with no content return None.
    assert (
        parse_attempt_retro(
            "## What I tried\n\n## What worked\n",
            run_id="run-1",
            attempt_id="att-3",
            outcome="ok",
        )
        is None
    )

    # Malformed / string / missing fields deserialize cleanly.
    coerced = AttemptRetro.from_evidence_dict(
        {
            "run_id": "run-x",
            "attempt_id": "att-x",
            "outcome": "failed",
            "source": "unexpected",
            "what_tried": "single string",
            "what_worked": None,
            "what_didnt": 42,
            "created_at": "",
        }
    )
    assert coerced.source == "mined"
    assert coerced.what_tried == ("single string",)
    assert coerced.what_worked == ()
    assert coerced.what_didnt == ()
    assert coerced.created_at


# ── mine_attempt_retro ───────────────────────────────────────────────────────


def test_mine_attempt_retro_extracts_git_diff_events_error_and_findings(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.email", "test@example.com"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "config", "user.name", "Tester"],
        check=True,
        capture_output=True,
    )
    target = repo / "app.py"
    target.write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )
    target.write_text("x = 2\ny = 3\n", encoding="utf-8")

    retro = mine_attempt_retro(
        run_id="run-git",
        attempt_id="att-9",
        outcome="failed",
        worktree=repo,
        event_tail=[
            {"op": "read_file", "target": "app.py", "ok": True},
            {"tool": "pytest", "status": "failed", "error": "AssertionError on line 4"},
            {"stage": "lint", "status": "passed"},
        ],
        error="Stage timed out after 30s",
        verdict_findings=["Missing test for edge case"],
    )
    assert retro.source == "mined"
    assert retro.files_changed == ("app.py",)
    assert any("Modified workspace" in item for item in retro.what_tried)
    assert any("read_file: app.py" in item for item in retro.what_worked)
    assert any("AssertionError" in item for item in retro.what_didnt)
    assert any("Stage timed out" in item for item in retro.what_didnt)
    assert any("Missing test for edge case" in item for item in retro.what_didnt)
    assert any("Fix verification finding" in item for item in retro.what_next)
    assert any("Inspect changed files" in item for item in retro.what_next)


def test_mine_attempt_retro_swallows_git_errors_and_handles_minimal_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Non-git directory returns empty files cleanly.
    non_git = tmp_path / "plain"
    non_git.mkdir()
    retro_plain = mine_attempt_retro(
        run_id="run-plain",
        attempt_id="att-1",
        outcome="crashed",
        worktree=non_git,
    )
    assert retro_plain.source == "mined"
    assert retro_plain.files_changed == ()
    assert any("Executed attempt att-1" in item for item in retro_plain.what_tried)
    assert any("Inspect attempt logs" in item for item in retro_plain.what_next)

    # Subprocess TimeoutExpired is swallowed gracefully.
    def _raise_timeout(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd="git", timeout=5.0)

    monkeypatch.setattr(subprocess, "run", _raise_timeout)
    retro_timeout = mine_attempt_retro(
        run_id="run-to",
        attempt_id="att-2",
        outcome="timed_out",
        worktree=non_git,
        error="worker crash",
    )
    assert retro_timeout.files_changed == ()
    assert "worker crash" in retro_timeout.what_didnt


# ── dedupe_retros, render_prior_attempts_context & telemetry ─────────────────


@pytest.mark.ac("SPEC-121626-52fd/AC-6")
def test_dedupe_retros_and_render_prior_attempts_context_tiers_and_consensus() -> None:
    r_old = AttemptRetro(
        run_id="run-1",
        attempt_id="att-1",
        outcome="failed",
        source="mined",
        what_tried=("Tried approach A",),
        what_worked=("Setup succeeded",),
        what_didnt=("Patch hunk failed to apply", "JSON decode error"),
        what_next=("Re-read target file before editing",),
        files_changed=("src/foo.py",),
        created_at="2026-12-16T10:00:00+00:00",
    )
    r_new = AttemptRetro(
        run_id="run-1",
        attempt_id="att-2",
        outcome="timed_out",
        source="agent",
        what_tried=("Tried approach B", "Ran focused tests"),
        what_worked=("Unit tests passed",),
        what_didnt=("Patch hunk failed to apply", "Hit timeout waiting on subprocess"),
        what_next=("Re-read target file before editing", "Increase bounded timeout"),
        files_changed=("src/foo.py", "src/bar.py"),
        created_at="2026-12-16T11:00:00+00:00",
    )
    r_dup_older = AttemptRetro(
        run_id="run-1",
        attempt_id="att-2",
        outcome="failed",
        source="mined",
        what_didnt=("Stale duplicate",),
        created_at="2026-12-16T10:30:00+00:00",
    )

    deduped = dedupe_retros([r_old, r_dup_older, r_new])
    assert [(r.run_id, r.attempt_id, r.source) for r in deduped] == [
        ("run-1", "att-2", "agent"),
        ("run-1", "att-1", "mined"),
    ]

    assert render_prior_attempts_context([]) == ""
    assert render_prior_attempts_context([r_new], max_chars=0) == ""

    full = render_prior_attempts_context([r_old, r_dup_older, r_new], max_chars=2500)
    assert "Cross-Attempt Consensus" in full
    assert "Repeated blocker (2x): Patch hunk failed to apply" in full
    assert "Repeated next step (2x): Re-read target file before editing" in full
    # Newest attempt appears before older attempt.
    assert full.index("Attempt att-2") < full.index("Attempt att-1")

    # Tight budget drops oldest entries before failing budget, and tiny budget clips cleanly.
    tight = render_prior_attempts_context([r_old, r_new], max_chars=260)
    assert len(tight) <= 260
    assert "Attempt att-2" in tight

    tiny = render_prior_attempts_context([r_old, r_new], max_chars=40)
    assert len(tiny) <= 40

    micro = render_prior_attempts_context([r_old, r_new], max_chars=2)
    assert len(micro) <= 2

    # Telemetry counts ready for PackRefinery.
    counts = retro_telemetry_counts([r_old, r_dup_older, r_new])
    assert counts == {
        "total_retros": 2,
        "agent_retros": 1,
        "mined_retros": 1,
        "repeated_error_patterns": 1,
        "edit_format_signals": 2,
        "decode_signals": 1,
        "timeout_signals": 2,
    }


# ── Wiring into graph_executor and interactive turn executor ─────────────────


class _RetroPipelineDispatcher:
    def __init__(self) -> None:
        self.prompts: list[tuple[str, str]] = []
        self._verify_calls = 0

    def supports(self, agent_name: str, node_name: str) -> bool:
        return True

    async def run(
        self,
        *,
        run_id: str,
        node_name: str,
        agent_name: str,
        prompt: str,
        context: RunContext,
    ) -> DispatchResult:
        self.prompts.append((node_name, prompt))
        if node_name == "implement":
            return DispatchResult(
                ok=True,
                output=(
                    "Implemented change.\n"
                    "## What I tried\n- Edited handler\n"
                    "## What worked\n- Local check passed\n"
                ),
            )
        self._verify_calls += 1
        if self._verify_calls == 1:
            context["verification_report"] = {
                "verdict": "NEEDS-REPAIR",
                "findings": ["Missing null check"],
            }
            return DispatchResult(
                ok=True,
                output='MAISTRO_RESULT={"verdict": "NEEDS-REPAIR", "findings": ["Missing null check"]}',
            )
        context["verification_report"] = {"verdict": "MERGE-READY", "findings": []}
        return DispatchResult(ok=True, output='MAISTRO_RESULT={"verdict": "MERGE-READY"}')


def _attempt_metadata(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        meta = result.get("metadata")
        return dict(meta) if isinstance(meta, dict) else {}
    meta = getattr(result, "metadata", None)
    return dict(meta) if isinstance(meta, dict) else {}


@pytest.mark.asyncio
async def test_graph_executor_captures_retros_to_canonical_attempt_and_injects_on_retry() -> None:
    project_store = InMemoryProjectScopeStore()
    workspace_id = "ws-retro"
    project = await project_store.create_root(workspace_id)
    run_store = InMemoryRunStore(project_store=project_store)
    durable_store = CanonicalDurableRunStore(run_store, InMemoryGraphContinuationStore())

    dag = BuildersDAG(
        stages=(
            StageSpec(
                name="implement",
                agent_name="mason",
                role=AgentRole.CODER,
                prompt_template="Implement {title}",
            ),
            StageSpec(
                name="verify",
                agent_name="verifier",
                role=AgentRole.REVIEWER,
                prompt_template="Verify {implement}",
            ),
        ),
        edges=(("implement", "verify"),),
        gates={"verify": verdict_gate(max_iterations=2)},
        loop_targets={"verify": "implement"},
    )
    dispatcher = _RetroPipelineDispatcher()
    result = await run_builders_dag(
        dag,
        dispatcher,
        params={"title": "Retro wiring"},
        run_store=run_store,
        durable_store=durable_store,
        workspace_id=workspace_id,
        project_id=project.project_id,
    )
    assert result.ok is True
    assert result.run.canonical_run_id is not None

    # Second implement prompt received prior-attempt context automatically.
    implement_prompts = [p for name, p in dispatcher.prompts if name == "implement"]
    assert len(implement_prompts) == 2
    assert "Prior Attempts Context" in implement_prompts[1]
    assert "Missing null check" in implement_prompts[1]

    # Canonical Attempt metadata persisted AttemptRetro evidence in RunStore.
    node_runs = await run_store.list_node_runs(result.run.canonical_run_id)
    persisted_retros: list[dict[str, Any]] = []
    for nr in node_runs:
        for attempt in await run_store.list_attempts(nr.node_run_id):
            meta = _attempt_metadata(attempt.result)
            if ATTEMPT_RETRO_EVIDENCE_KEY in meta:
                persisted_retros.append(meta[ATTEMPT_RETRO_EVIDENCE_KEY])
    assert len(persisted_retros) >= 2
    assert any(item["source"] == "agent" for item in persisted_retros)
    assert any(item["source"] == "mined" for item in persisted_retros)


class _FakeTurnRunner:
    def __init__(self, response: dict[str, Any]) -> None:
        self._response = response
        self.seen_messages: list[dict[str, Any]] = []

    async def execute_turn(self, *, messages: list[dict[str, Any]]) -> dict[str, Any]:
        self.seen_messages = list(messages)
        return self._response


@pytest.mark.asyncio
async def test_interactive_turn_executor_injects_prior_retros_and_mines_failure() -> None:
    project_store = InMemoryProjectScopeStore()
    workspace_id = "ws-interactive-retro"
    project = await project_store.create_root(workspace_id)
    run_store = InMemoryRunStore(project_store=project_store)
    durable_store = CanonicalDurableRunStore(run_store, InMemoryGraphContinuationStore())
    executor = CanonicalInteractiveTurnExecutor(
        run_store=run_store,
        durable_store=durable_store,
        workspace_id=workspace_id,
        project_id=project.project_id,
    )

    prior = AttemptRetro(
        run_id="run-prev",
        attempt_id="att-prev",
        outcome="failed",
        source="mined",
        what_didnt=("Old test failed",),
        what_next=("Check fixture wiring",),
    )
    runner = _FakeTurnRunner({"stop_reason": "error", "error": "tool crashed"})
    original_messages = [{"role": "user", "content": "Fix it"}]

    turn_result = await executor.execute(
        session_id="sess-1",
        repo="acme/app",
        prompt="Fix it",
        messages=original_messages,
        runner=runner,
        prior_retros=[prior],
    )
    assert turn_result.status is RunStatus.FAILED
    assert len(original_messages) == 1  # caller list never mutated
    assert runner.seen_messages[0]["role"] == "system"
    assert "Prior Attempts Context" in runner.seen_messages[0]["content"]
    assert "Old test failed" in runner.seen_messages[0]["content"]
    assert turn_result.retro is not None
    assert turn_result.retro.source == "mined"
    assert "tool crashed" in turn_result.retro.what_didnt

    # Persisted on canonical failed Attempt evidence.
    node_runs = await run_store.list_node_runs(turn_result.run_id)
    attempts = await run_store.list_attempts(node_runs[0].node_run_id)
    assert ATTEMPT_RETRO_EVIDENCE_KEY in _attempt_metadata(attempts[0].result)


# ── Hypothesis property tests ────────────────────────────────────────────────


_line_strategy = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n"),
    min_size=1,
    max_size=120,
)
_retro_strategy = st.builds(
    AttemptRetro,
    run_id=st.from_regex(r"run-[a-z0-9]{1,8}", fullmatch=True),
    attempt_id=st.from_regex(r"att-[a-z0-9]{1,8}", fullmatch=True),
    outcome=st.sampled_from(["completed", "failed", "timed_out", "needs_repair"]),
    source=st.sampled_from(["agent", "mined"]),
    what_tried=st.lists(_line_strategy, max_size=5).map(tuple),
    what_worked=st.lists(_line_strategy, max_size=5).map(tuple),
    what_didnt=st.lists(_line_strategy, max_size=5).map(tuple),
    what_next=st.lists(_line_strategy, max_size=5).map(tuple),
    files_changed=st.lists(st.from_regex(r"src/[a-z]{1,8}\.py", fullmatch=True), max_size=4).map(
        tuple
    ),
    created_at=st.sampled_from(
        [
            "2026-12-16T08:00:00+00:00",
            "2026-12-16T09:00:00+00:00",
            "2026-12-16T10:00:00+00:00",
            "2026-12-16T11:00:00+00:00",
        ]
    ),
)


@settings(max_examples=80)
@given(
    retros=st.lists(_retro_strategy, max_size=12),
    max_chars=st.integers(min_value=0, max_value=4000),
)
def test_property_render_prior_attempts_context_strictly_obeys_max_chars(
    retros: list[AttemptRetro],
    max_chars: int,
) -> None:
    rendered = render_prior_attempts_context(retros, max_chars=max_chars)
    assert len(rendered) <= max_chars
    if not retros or max_chars == 0:
        assert rendered == ""
