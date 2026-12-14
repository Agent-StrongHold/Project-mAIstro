"""Fusion judge, propose provenance, and fan-out import-surface tests (#2827).

Covers the acceptance criteria that live in node behavior:

- the judge is blind to lane identity (a test proves it — #2827 AC 2);
- test results reach the judge before scores, and a candidate whose required
  tests failed cannot outrank a passing one unless the rubric allows it, with
  the applied rule recorded in the output (#2827 AC 3);
- every proposed hunk carries per-file provenance (#2827 AC 4);
- importing the runs store does not cycle through the fusion fan-out node's
  child-run launch path.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import (
    binding_scope_policy,
    new_in_memory_effect_context,
)
from maistro.capabilities.model_chat import MODEL_CHAT_CAPABILITY
from maistro.capabilities.providers.llm_gateway import (
    DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
    MODEL_GATEWAY_CREDENTIAL_PROVIDER,
)
from maistro.credentials.types import CredentialRecord
from maistro.graph.nodes import get_node
from maistro.graph.nodes.base import NodeContext
from maistro.graph.nodes.fusion_judge import (
    FusionJudgeIn,
    FusionJudgeNode,
    _anonymized_candidates,
    _build_judge_prompt,
    _governed_judge_call,
    _judge_gateway_endpoint,
    _parse_judge_response,
)
from maistro.graph.nodes.fusion_propose import FusionProposeIn, FusionProposeNode
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.router import CostAwareRouter
from maistro.providers.types import ModelMetadata

MAISTRO_CORE_SRC = (Path(__file__).resolve().parents[3] / "src").resolve()


def _judge_context() -> NodeContext:
    return NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id="fusion_judge",
        workspace_id="ws",
        project_id="proj",
        metadata={},
    )


def _propose_context() -> NodeContext:
    return NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id="fusion_propose",
        workspace_id="ws",
        project_id="proj",
        metadata={},
    )


def _candidate(lane_id: str, *, total: int, passed: int, required_passed: bool = True) -> dict:
    return {
        "lane_id": lane_id,
        "test_results": {
            "total_tests": total,
            "passed_tests": passed,
            "failed_tests": total - passed,
            "required_tests_passed": required_passed,
        },
        "diff_summary": f"diff for {lane_id}",
        "file_changes": [{"path": "src/x.py", "diff": "+x = 1"}],
    }


def test_judge_prompt_is_blind_to_lane_identity() -> None:
    """The prompt the judge model sees never carries a lane identity (#2827 AC 2)."""

    candidates = [
        _candidate("lane-001-4f19c2ab", total=10, passed=10),
        _candidate("lane-002-9b7de310", total=10, passed=8),
    ]
    anonymized, lane_map = _anonymized_candidates(candidates)
    prompt = _build_judge_prompt(anonymized, rubric_text="")

    for candidate in candidates:
        assert candidate["lane_id"] not in prompt
    assert "lane-001-4f19c2ab" not in prompt
    assert "lane-002-9b7de310" not in prompt
    # Candidates appear under anonymized ids, tests included.
    assert "--- candidate_1 ---" in prompt
    assert "--- candidate_2 ---" in prompt
    assert "Test Results:" in prompt
    # The reconstruction map stays in the node, not in the prompt.
    assert lane_map["candidate_1"] == "lane-001-4f19c2ab"


def test_judge_prompt_is_blind_to_real_test_result_payloads() -> None:
    """A stage-2 TestResult dump leaks nothing to the judge (#2827 AC 2).

    Stage 2 records TestResults whose lane_id/run_id name the lane and whose
    pytest output carries the lane worktree path. The anonymized view the
    prompt is built from drops the identity fields and scrubs the lane id out
    of the free-text fields — probed here with the exact payload shape stage
    2 emits, not a hand-crafted dict that omits them.
    """

    from maistro.graph.nodes.fusion_test_run import TestResult

    lane_id = "lane-001-secret42"
    run_id = "run-secret-99"
    worktree_hint = "/tmp/fusion/lane-001-secret42/worktree"
    result = TestResult(
        lane_id=lane_id,
        run_id=run_id,
        passed=True,
        total_tests=4,
        passed_tests=4,
        output=f"4 passed in 0.10s (worktree {worktree_hint})\n",
        error=None,
        required_tests_passed=True,
    )
    candidates = [
        {"lane_id": lane_id, "test_results": result.model_dump()},
        # A lane can also hand the judge a raw string instead of a record:
        # free text is scrubbed too, never passed through verbatim.
        {"lane_id": lane_id, "test_results": f"all green — signed {lane_id}"},
        # And an unrecognizable record shape passes through unchanged (the
        # judge sees no identity it could read from a bare list).
        {"lane_id": lane_id, "test_results": ["opaque", lane_id]},
    ]

    anonymized, _ = _anonymized_candidates(candidates)
    prompt = _build_judge_prompt(anonymized, rubric_text="")

    assert lane_id not in prompt
    assert run_id not in prompt
    assert worktree_hint not in prompt
    # The verdict and counts the judge is allowed to see survive the scrub.
    assert '"passed": true' in prompt
    assert '"total_tests": 4' in prompt
    assert f"signed {lane_id}" not in prompt


def _offline_out(node: FusionJudgeNode, inputs: FusionJudgeIn, ctx: NodeContext):
    return asyncio.run(node._execute(inputs, ctx))


def test_failing_required_tests_cannot_outrank_passing() -> None:
    """Required-test failure dominates score in the default rule (#2827 AC 3)."""

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            _candidate("lane-a", total=10, passed=9, required_passed=False),
            _candidate("lane-b", total=10, passed=6, required_passed=True),
        ],
    )

    out = _offline_out(node, inputs, ctx)

    # The offline ranking scores pass-rate 0.9 vs 0.6 — yet the failing-required
    # candidate cannot take the top rank.
    assert out.required_test_rule_enforced is True
    assert out.ranked_candidates[0].lane_id == "lane-b"
    assert out.ranked_candidates[0].required_tests_passed is True
    assert out.ranked_candidates[1].required_tests_passed is False
    assert out.ranked_candidates[1].overall_score == pytest.approx(0.9)
    # Ranks are re-assigned after the rule, and stage-2 results travel with them.
    assert [c.rank for c in out.ranked_candidates] == [1, 2]
    assert out.ranked_candidates[1].test_results_summary["total_tests"] == 10
    # Stage-2 results are forwarded on the output, named for the propose
    # stage's by-field-name input merge — the canonical path for results to
    # reach the proposal.
    assert out.test_results == [candidate["test_results"] for candidate in inputs.candidates]


def test_untested_candidate_cannot_outrank_a_tested_one() -> None:
    """An unknown stage-2 verdict is unproven, not passing (fail-closed).

    A candidate with no recorded test results — or one that does not state
    the required-tests verdict — cannot outrank a candidate whose required
    tests are recorded as passing, however good its other signals look.
    """

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            {"lane_id": "lane-untested", "test_results": {}, "diff_summary": "looks great"},
            {
                "lane_id": "lane-tested",
                "test_results": {
                    "total_tests": 2,
                    "passed_tests": 2,
                    "required_tests_passed": True,
                },
            },
            {"lane_id": "lane-no-verdict", "test_results": {"total_tests": 4, "passed_tests": 4}},
        ],
    )

    out = _offline_out(node, inputs, ctx)

    top = out.ranked_candidates[0]
    assert top.lane_id == "lane-tested", "only a recorded required-tests pass can top the rank"
    assert top.required_tests_passed is True
    # The other two: an empty record and a record without the verdict field
    # both fail closed.
    assert [c.required_tests_passed for c in out.ranked_candidates[1:]] == [False, False]


def test_rubric_override_lets_failing_candidate_outrank_and_records_it() -> None:
    """The rubric's explicit override wins — and the output shows it did (#2827 AC 3)."""

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            _candidate("lane-a", total=10, passed=9, required_passed=False),
            _candidate("lane-b", total=10, passed=6, required_passed=True),
        ],
        allow_failing_required_to_outrank=True,
    )

    out = _offline_out(node, inputs, ctx)

    assert out.required_test_rule_enforced is False
    assert out.ranked_candidates[0].lane_id == "lane-a"
    assert out.ranked_candidates[0].required_tests_passed is False


def test_offline_fallback_reports_no_model_judgment() -> None:
    """No binding declared: no model scores are invented, and the output says so."""

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            _candidate("lane-a", total=4, passed=4),
            _candidate("lane-b", total=0, passed=0),
        ],
    )

    out = _offline_out(node, inputs, ctx)

    assert out.fallback_used is True
    assert out.judge_model == ""
    # Deterministic: a fully passing candidate outranks a candidate with no tests.
    assert out.ranked_candidates[0].overall_score == pytest.approx(1.0)
    assert out.ranked_candidates[1].overall_score == pytest.approx(0.0)


def test_offline_ranking_carries_the_lanes_recorded_file_provenance() -> None:
    """The offline ranking records which files each candidate claims (AC 4).

    Without a model there are no invented scores — and no invented hunks: the
    per-file provenance passes through the files (and any pre-computed hunks)
    the lane itself recorded in ``file_changes``, and invents nothing for a
    candidate that recorded no file changes.
    """

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            {
                "lane_id": "lane-a",
                "test_results": {
                    "total_tests": 4,
                    "passed_tests": 4,
                    "required_tests_passed": True,
                },
                "file_changes": [
                    {
                        "path": "src/x.py",
                        "diff": "+x = 1",
                        "hunks": [{"old_content": "x = 0\n", "new_content": "x = 1\n"}],
                    }
                ],
            },
            _candidate("lane-b", total=0, passed=0),
        ],
    )

    out = _offline_out(node, inputs, ctx)

    top = out.ranked_candidates[0]
    assert top.lane_id == "lane-a"
    assert len(top.file_provenance) == 1
    assert top.file_provenance[0].file_path == "src/x.py"
    assert top.file_provenance[0].candidate_lane_id == "lane-a"
    assert top.file_provenance[0].hunks == [{"old_content": "x = 0\n", "new_content": "x = 1\n"}]
    # The un-judged nature stays visible on the provenance record.
    assert "offline" in top.file_provenance[0].rationale
    # No hunks recorded by the lane: the provenance names the file but
    # invents no hunk content.
    second = out.ranked_candidates[1]
    assert second.lane_id == "lane-b"
    assert second.file_provenance[0].file_path == "src/x.py"
    assert second.file_provenance[0].hunks == []


def test_offline_provenance_refuses_malformed_lane_records() -> None:
    """Malformed lane file-change records contribute no provenance."""

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            {
                "lane_id": "lane-a",
                "test_results": {
                    "total_tests": 1,
                    "passed_tests": 1,
                    "required_tests_passed": True,
                },
                "file_changes": [
                    "not a mapping",  # non-mapping entry: skipped
                    {"path": ""},  # no path: skipped
                    {"path": "src/ok.py", "hunks": "not a list"},  # hunks ignored
                    {
                        "path": "src/with-hunks.py",
                        "hunks": [{"old_content": "a", "new_content": "b"}],
                    },
                ],
            }
        ],
    )

    out = _offline_out(node, inputs, ctx)

    provenance = out.ranked_candidates[0].file_provenance
    assert [fp.file_path for fp in provenance] == ["src/ok.py", "src/with-hunks.py"]
    assert provenance[0].hunks == []
    assert provenance[1].hunks == [{"old_content": "a", "new_content": "b"}]


def test_offline_provenance_ignores_a_non_list_file_changes_record() -> None:
    """A lane whose file_changes record is not a list yields no provenance."""

    node = FusionJudgeNode()
    ctx = _judge_context()
    inputs = FusionJudgeIn(
        rubric_id="r1",
        candidates=[
            {
                "lane_id": "lane-a",
                "test_results": {
                    "total_tests": 1,
                    "passed_tests": 1,
                    "required_tests_passed": True,
                },
                "file_changes": "src/x.py only",
            }
        ],
    )

    out = _offline_out(node, inputs, ctx)

    assert out.ranked_candidates[0].file_provenance == []


def test_governed_judge_response_parsing_is_fail_closed() -> None:
    """The governed path parses the judge JSON and refuses to invent scores."""

    plain = '{"ranked_candidates": [{"candidate_id": "candidate_1", "overall_score": 0.8}]}'
    fenced = f"```json\n{plain}\n```"
    prose = f"Verdict follows:\n{plain}\nThat is all."
    for content in (plain, fenced, prose):
        parsed = _parse_judge_response(content)
        assert parsed["ranked_candidates"][0]["overall_score"] == 0.8

    with pytest.raises(ValueError, match="no JSON object"):
        _parse_judge_response("the judge declines to answer")
    with pytest.raises(ValueError, match="missing ranked_candidates"):
        _parse_judge_response('{"scores": [1, 2, 3]}')


def test_proposed_hunks_carry_per_file_provenance() -> None:
    """Every proposed hunk names its lane, judge score, and rationale (#2827 AC 4)."""

    node = FusionProposeNode()
    ctx = _propose_context()
    inputs = FusionProposeIn(
        ranked_candidates=[
            {
                "candidate_id": "candidate_1",
                "lane_id": "lane-001-4f19c2ab",
                "overall_score": 0.9,
                "judge_model": "gpt-4o",
                "rubric_used": "r1",
                "blind_judgment": True,
                "file_provenance": [
                    {
                        "file_path": "src/x.py",
                        "score": 0.9,
                        "rationale": "correct fix",
                        "hunks": [{"old_content": "a", "new_content": "b"}],
                    }
                ],
            }
        ],
        test_results=[
            {"lane_id": "lane-001-4f19c2ab", "passed": True, "required_tests_passed": True}
        ],
    )

    out = asyncio.run(node._execute(inputs, ctx))

    assert out.proposal_id
    files = {f.file_path: f for f in out.proposal.proposed_files}
    assert set(files) == {"src/x.py"}
    hunks = files["src/x.py"].hunks
    assert len(hunks) == 1
    hunk = hunks[0]
    assert hunk.candidate_lane_id == "lane-001-4f19c2ab"
    assert hunk.judge_score == pytest.approx(0.9)
    assert hunk.candidate_score == pytest.approx(0.9)
    assert hunk.judge_rationale == "correct fix"
    assert files["src/x.py"].candidates_affected == ["lane-001-4f19c2ab"]
    # Stage-2 results reach the proposal surface by lane.
    assert out.proposal.test_results_by_lane["lane-001-4f19c2ab"]["passed"] is True


def test_runs_store_import_does_not_cycle_through_fan_out() -> None:
    """Importing maistro.runs.store must not walk the fusion fan-out import path.

    Regression: fusion_fan_out imported maistro.graph.durable_runs at module
    top level, closing store -> graph -> nodes -> durable_runs -> runs.store.
    """

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import maistro.runs.store; import maistro.graph.nodes; print('ok')",
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(MAISTRO_CORE_SRC)},
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout


def test_fan_out_child_run_launch_imports_lazily() -> None:
    """The child-run launch path resolves durable runs at call time, not import time."""

    node_cls = get_node("fusion.fan_out")
    source = inspect.getsource(node_cls._launch_lane)
    assert "from maistro.graph.durable_runs import run_durable_graph" in source


# ---------------------------------------------------------------------------
# The governed completion path (#2827 stage 3): one model call through the
# canonical model.chat egress, blind over the wire, fail-closed on garbage.
# ---------------------------------------------------------------------------


def _judge_registry() -> InMemoryProviderRegistry:
    return InMemoryProviderRegistry(
        models=[
            ModelMetadata(
                name="gpt-4o",
                provider="test-gw",
                cost_per_1k_input=0.5,
                cost_per_1k_output=1.0,
                latency_p50_ms=100,
            )
        ]
    )


def _judge_effects(workspace_id: str, project_id: str):
    """An in-memory effect context with the model.chat binding the judge node
    resolves and the gateway credential that binding authorizes."""

    effects = new_in_memory_effect_context(policy_evaluator=binding_scope_policy)
    effects.credentials.add(
        workspace_id=workspace_id,
        project_id=project_id,
        record=CredentialRecord(
            key_id=DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,
            provider=MODEL_GATEWAY_CREDENTIAL_PROVIDER,
            api_key="test-litellm-key",
        ),
    )
    return effects


def _patch_gateway_with_judge_response(
    monkeypatch: pytest.MonkeyPatch, ranked_payload: dict, captured: list
) -> None:
    """A fake gateway that records what the judge model was sent and answers
    with the given ranked-candidates JSON."""

    body = {
        "model": "gpt-4o",
        "choices": [{"message": {"role": "assistant", "content": json.dumps(ranked_payload)}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 7},
    }

    class _Resp:
        status_code = 200

        def json(self) -> dict:
            return body

    class _Client:
        def __init__(self, *a, **kw) -> None: ...

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *a) -> None: ...

        async def post(self, url, **kw) -> _Resp:
            captured.append({"url": url, **kw})
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)


@pytest.mark.asyncio
async def test_governed_binding_judges_through_the_model_call_and_records_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A declared binding routes the judgment through the governed egress.

    The judge model's scores — not the offline pass-rate proxy — set the
    ranking, per-file provenance survives the round trip, and the output
    records that a real model judged (`fallback_used` False, model named).
    """

    workspace_id, project_id = "ws-fusion", "proj-fusion"
    effects = _judge_effects(workspace_id, project_id)
    await effects.bindings.put(
        Binding(
            binding_id="fusion-judge-binding",
            workspace_id=workspace_id,
            project_id=project_id,
            capability=MODEL_CHAT_CAPABILITY,
            credential_refs=(DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF,),
        )
    )
    captured: list[dict] = []
    _patch_gateway_with_judge_response(
        monkeypatch,
        {
            "ranked_candidates": [
                {
                    "candidate_id": "candidate_2",
                    "overall_score": 0.95,
                    "file_provenance": [
                        {
                            "file_path": "src/x.py",
                            "score": 0.95,
                            "rationale": "clean fix",
                            "hunks": [],
                        }
                    ],
                },
                {"candidate_id": "candidate_1", "overall_score": 0.55},
            ]
        },
        captured,
    )
    monkeypatch.setenv("MAISTRO_LLM_BASE_URL", "http://gw:4000")

    node = FusionJudgeNode(
        effect_context=effects,
        registry=_judge_registry(),
        router=CostAwareRouter(_judge_registry()),
    )
    ctx = NodeContext(
        run_id="run-1",
        dag_id="dag-1",
        node_id="fusion_judge",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        workspace_id=workspace_id,
        project_id=project_id,
        metadata={},
    )
    inputs = FusionJudgeIn(
        rubric_id="r1",
        binding_id="fusion-judge-binding",
        model="gpt-4o",
        candidates=[
            _candidate("lane-a", total=10, passed=10),
            _candidate("lane-b", total=10, passed=10),
        ],
    )

    out = await node._execute(inputs, ctx)

    # A real model judged, and its ranking — not the offline pass-rate — won.
    assert out.fallback_used is False
    assert out.judge_model == "gpt-4o"
    assert out.ranked_candidates[0].candidate_id == "candidate_2"
    assert out.ranked_candidates[0].overall_score == pytest.approx(0.95)
    assert out.ranked_candidates[0].lane_id == "lane-b"
    assert out.ranked_candidates[0].file_provenance[0].rationale == "clean fix"
    # The required-test rule still applies to model-ranked candidates.
    assert out.required_test_rule_enforced is True
    assert [c.rank for c in out.ranked_candidates] == [1, 2]

    # One governed POST went out, blind: no lane identity in the payload.
    assert len(captured) == 1
    payload = json.dumps(captured[0]["json"])
    assert "lane-a" not in payload and "lane-b" not in payload
    assert "Test Results:" in payload


async def test_governed_call_requires_an_effect_authority_and_a_binding() -> None:
    """The governed path fails closed: no effect authority or no binding id,
    no model call — even though the binding_id field alone decided the branch."""

    ctx = _judge_context()
    inputs = FusionJudgeIn(rubric_id="r1", binding_id="some-binding")

    with pytest.raises(RuntimeError, match="no effect_context authority"):
        await _governed_judge_call("prompt", inputs, ctx, None, None, None)

    with pytest.raises(RuntimeError, match="governed call requires a binding_id"):
        await _governed_judge_call(
            "prompt",
            FusionJudgeIn(rubric_id="r1", binding_id=""),
            ctx,
            object(),
            None,
            None,
        )


def test_judge_gateway_endpoint_refuses_without_a_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No LLM base URL configured is a refusal, not an empty completion."""

    for name in ("MAISTRO_LLM_BASE_URL", "LITELLM_URL", "LITELLM_API_BASE"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(RuntimeError, match="no LLM base URL configured"):
        _judge_gateway_endpoint(timeout_s=120.0)


def test_judge_gateway_endpoint_comes_from_the_environment_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gateway is named by env, like every other governed caller."""

    monkeypatch.setenv("MAISTRO_LLM_BASE_URL", "http://gw-first:4000/")
    monkeypatch.setenv("LITELLM_URL", "http://gw-second:4000")

    endpoint = _judge_gateway_endpoint(timeout_s=120.0)

    assert str(endpoint.base_url).rstrip("/") == "http://gw-first:4000"


def test_parse_judge_response_rejects_non_object_json() -> None:
    """A JSON array is not a judgment: fail closed rather than invent scores."""

    with pytest.raises(ValueError, match="carried no JSON object"):
        _parse_judge_response("[1, 2, 3]")
