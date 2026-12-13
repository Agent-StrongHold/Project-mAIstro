"""`fusion.judge` — Blind judge with per-file provenance.

This is stage 3 of the Best-of-N fusion contract (#2827). The judge scores candidates
without knowing which lane produced which candidate, after their tests have already
run (#2827 stage 2: tests before the judge). It returns scores and per-file
provenance for each proposed hunk.

Two execution modes, both blind:

- **Governed completion** (a ``binding_id`` is declared): one model call through the
  same governed model egress every other billable node uses (llm_summarize
  precedent). The response must carry the scored JSON; anything unparsable fails
  the node rather than inventing scores.
- **Deterministic offline ranking** (no ``binding_id``): no model call is made and
  no model scores are invented — candidates are ranked by their recorded test
  results and the output says so via ``fallback_used``. A surface can therefore
  never mistake an un-judged ranking for a model judgment.

Ranking rule (#2827): a candidate whose required tests failed cannot outrank a
candidate whose required tests passed, unless the rubric explicitly allows it
(``allow_failing_required_to_outrank``) — and the output records which way the
rule was applied so the surface can show it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from maistro.graph.nodes import register_node
from maistro.graph.nodes.base import (
    BaseNode,
    NodeContext,
    ReplaySemantics,
)

_JUDGE_SYSTEM_PROMPT = (
    "You are a blind judge evaluating code candidates. You do NOT know which "
    "lane/agent produced which candidate. Score each candidate 0.0-1.0 based on "
    "the rubric. Respond with JSON only."
)

_DEFAULT_RUBRIC = "Evaluate correctness, code quality, test coverage, and adherence to the brief."


class FileProvenance(BaseModel):
    """Per-file provenance for a judged candidate."""

    file_path: str
    candidate_lane_id: str  # Hidden from judge, recorded for provenance
    score: float = Field(ge=0.0, le=1.0)
    rationale: str = ""
    hunks: list[dict[str, Any]] = Field(default_factory=list)


class CandidateScore(BaseModel):
    """Score for one candidate."""

    candidate_id: str  # Anonymized ID (not lane_id)
    lane_id: str  # Actual lane ID (hidden from judge prompt)
    overall_score: float = Field(ge=0.0, le=1.0)
    file_provenance: list[FileProvenance] = Field(default_factory=list)
    test_results_summary: dict[str, Any] = Field(default_factory=dict)
    required_tests_passed: bool = True
    rank: int = 0


class FusionJudgeIn(BaseModel):
    """Inputs for the fusion judge stage."""

    candidates: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Candidates with test results from test_run stage",
    )
    rubric_id: str = Field(description="Rubric identifier for judging")
    model: str = Field(default="gpt-4o", description="Model to use for judging")
    blind_judge: bool = Field(default=True, description="Judge must not see lane identity")
    rubric_text: str = Field(default="", description="Optional inline rubric text")
    binding_id: str = Field(
        default="",
        description=(
            "Pre-authorized model.chat binding for the governed judge completion. "
            "Empty means no model call: the offline deterministic ranking runs and "
            "the output records fallback_used."
        ),
    )
    allow_failing_required_to_outrank: bool = Field(
        default=False,
        description=(
            "The rubric's explicit escape hatch (#2827): when False — the default — "
            "a candidate with failing required tests cannot outrank a passing one."
        ),
    )


class FusionJudgeOut(BaseModel):
    """Output from the fusion judge stage."""

    ranked_candidates: list[CandidateScore] = Field(default_factory=list)
    # The stage-2 test results the judge received, forwarded per candidate so
    # the canonical executor's by-field-name merge hands them to the propose
    # stage — the proposal's per-lane test table is the judge's own input,
    # not a re-derivation.
    test_results: list[dict[str, Any]] = Field(default_factory=list)
    judge_model: str = ""
    rubric_used: str = ""
    blind_judgment: bool = True
    # True when no governed model judged (no binding declared): the ranking is
    # the deterministic offline one, so a surface can show it was not judged.
    fallback_used: bool = False
    # Which way #2827's failing-required-tests rule was applied, so the surface
    # can show whether an override let a failing candidate outrank a passing one.
    required_test_rule_enforced: bool = False


def _scrub_identity(text: Any, lane_id: str, anon_id: str) -> Any:
    """Redact a lane's own id from lane-supplied free text.

    diff summaries, diffs, and recorded test output are written by the lane,
    so a lane can (accidentally or deliberately) sign its work. The judge
    sees the anonymized id instead.
    """

    if isinstance(text, str) and lane_id and lane_id in text:
        return text.replace(lane_id, anon_id)
    return text


def _anonymized_test_results(test_results: Any, lane_id: str, anon_id: Any) -> Any:
    """A blind view of one candidate's stage-2 test results.

    Stage-2 records ``TestResult`` dumps whose ``lane_id``/``run_id`` name the
    lane outright and whose ``output``/``error`` text can name it (the pytest
    output carries the worktree path, which contains the lane id). The blind
    judge sees the pass/fail verdict and counts — never the identity fields,
    and no free text anywhere in the record carries the lane's own id: strings
    are scrubbed wherever they sit (mapping values, list items, nested
    records), and a non-text shape passes through only when it cannot carry
    the id as text.
    """

    if isinstance(test_results, Mapping):
        return {
            key: _anonymized_test_results(value, lane_id, anon_id)
            for key, value in test_results.items()
            if key not in ("lane_id", "run_id")
        }
    if isinstance(test_results, str):
        return _scrub_identity(test_results, lane_id, anon_id)
    if isinstance(test_results, list):
        return [_anonymized_test_results(item, lane_id, anon_id) for item in test_results]
    return test_results


def _anonymized_candidates(
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Strip lane identity; keep the anonymized-id map for provenance reconstruction."""

    anonymized: list[dict[str, Any]] = []
    lane_id_map: dict[str, str] = {}
    for i, candidate in enumerate(candidates):
        anon_id = f"candidate_{i + 1}"
        lane_id = str(candidate.get("lane_id", f"unknown_{i}"))
        lane_id_map[anon_id] = lane_id
        anonymized.append(
            {
                "candidate_id": anon_id,
                "test_results": _anonymized_test_results(
                    candidate.get("test_results", {}), lane_id, anon_id
                ),
                "diff_summary": _scrub_identity(
                    candidate.get("diff_summary", ""), lane_id, anon_id
                ),
                "file_changes": [
                    {
                        **file_change,
                        "diff": _scrub_identity(file_change.get("diff", ""), lane_id, anon_id),
                    }
                    for file_change in candidate.get("file_changes", [])
                    if isinstance(file_change, dict)
                ],
            }
        )
    return anonymized, lane_id_map


def _build_judge_prompt(anonymized: list[dict[str, Any]], rubric_text: str) -> str:
    """Build the blind judge prompt — candidates appear anonymized, tests first."""

    prompt_parts = [
        "Score each candidate 0.0-1.0 based on the rubric. Provide per-file rationale.",
        "",
        "RUBRIC:",
        rubric_text or _DEFAULT_RUBRIC,
        "",
        "CANDIDATES:",
    ]

    for candidate in anonymized:
        prompt_parts.append(f"\n--- {candidate['candidate_id']} ---")
        # Test results reach the judge before any score is asked for (#2827).
        prompt_parts.append(f"Test Results: {json.dumps(candidate.get('test_results', {}))}")
        prompt_parts.append(f"Diff Summary: {candidate.get('diff_summary', 'No diff provided')}")
        for file_change in candidate.get("file_changes", []):
            prompt_parts.append(f"File: {file_change.get('path', 'unknown')}")
            prompt_parts.append(f"Change: {file_change.get('diff', 'No diff')[:500]}")

    prompt_parts.extend(
        [
            "",
            "Return JSON with scores and per-file provenance for each candidate.",
            "Format: {",
            '  "ranked_candidates": [',
            "    {",
            '      "candidate_id": "candidate_1",',
            '      "overall_score": 0.85,',
            '      "file_provenance": [',
            '        {"file_path": "src/foo.py", "score": 0.9, "rationale": "...", "hunks": [...]}',
            "      ]",
            "    }",
            "  ]",
            "}",
        ]
    )

    return "\n".join(prompt_parts)


def _required_tests_passed(candidate: Mapping[str, Any]) -> bool:
    """Whether the candidate's required tests passed (stage-2 verdict).

    Fail-closed: a candidate with no recorded test results — or one whose
    stage-2 record does not state the required-tests verdict — is not proven
    to pass, so it cannot outrank a candidate that is. #2827's rule is about
    not letting unproven work beat tested work; an unknown verdict is
    unproven, not passing.
    """

    test_results = candidate.get("test_results") or {}
    if not test_results:
        return False
    return bool(test_results.get("required_tests_passed", False))


def _offline_ranking(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic no-model ranking from recorded test results.

    Blind by construction: it reads only the anonymized position and the test
    summary — never a lane id. No model scores are fabricated, and no hunk
    content is invented: per-file provenance passes through the files (and
    any pre-computed hunks) the lane itself recorded in ``file_changes``, so
    downstream stages can show which files each un-judged candidate claims.
    """

    ranked = []
    for i, candidate in enumerate(candidates):
        test_results = candidate.get("test_results") or {}
        total = int(test_results.get("total_tests", 0) or 0)
        passed = int(test_results.get("passed_tests", 0) or 0)
        score = round(passed / total, 4) if total > 0 else 0.0
        ranked.append(
            {
                "candidate_id": f"candidate_{i + 1}",
                "overall_score": score,
                "file_provenance": _offline_file_provenance(candidate, score),
            }
        )
    return ranked


def _lane_recorded_hunks(file_change: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The hunks the lane itself recorded on one file change, if any."""

    raw_hunks = file_change.get("hunks") or []
    if not isinstance(raw_hunks, list):
        return []
    return [hunk for hunk in raw_hunks if isinstance(hunk, dict)]


def _offline_file_provenance(candidate: dict[str, Any], score: float) -> list[dict[str, Any]]:
    """Per-file provenance from the candidate's own recorded file changes.

    The path comes from the lane's file change (``path`` or ``file_path``);
    hunks pass through only when the lane recorded them with content — the
    offline ranking never synthesizes old/new content on its own.
    """

    file_changes = candidate.get("file_changes") or []
    if not isinstance(file_changes, list):
        return []
    provenance: list[dict[str, Any]] = []
    for file_change in file_changes:
        if not isinstance(file_change, Mapping):
            continue
        file_path = str(file_change.get("path") or file_change.get("file_path") or "")
        if not file_path:
            continue
        provenance.append(
            {
                "file_path": file_path,
                "score": score,
                "rationale": "offline fallback ranking: not judged by a model",
                "hunks": _lane_recorded_hunks(file_change),
            }
        )
    return provenance


def _content_from_body(body: Mapping[str, Any]) -> str:
    """The gateway response shape's message content."""

    choices = body.get("choices") or [{}]
    first = choices[0] if choices else {}
    message = first.get("message", {}) or {}
    return str(message.get("content", "") or "")


def _parse_judge_response(content: str) -> dict[str, Any]:
    """Parse the judge's JSON payload, refusing to invent scores on garbage.

    Tolerates a fenced or surrounding-prose response by taking the outermost
    JSON object; anything unparsable, or a payload without the
    ``ranked_candidates`` list, fails the node (fail-closed).
    """

    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("fusion.judge: judge response carried no JSON object")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("fusion.judge: judge response JSON is not an object")
    if not isinstance(parsed.get("ranked_candidates"), list):
        raise ValueError("fusion.judge: judge response missing ranked_candidates list")
    return parsed


def _judge_gateway_endpoint(timeout_s: float) -> Any:
    """The gateway this node calls, from env; it never hardcodes credentials.

    Same env contract as llm.summarize: no base URL is a refusal, not an empty
    completion.
    """

    from maistro.capabilities.providers.llm_gateway import GatewayEndpoint

    def _env_first(*names: str) -> str:
        for name in names:
            value = os.environ.get(name)
            if value:
                return value
        return ""

    base_url = _env_first("MAISTRO_LLM_BASE_URL", "LITELLM_URL", "LITELLM_API_BASE").rstrip("/")
    if not base_url:
        raise RuntimeError("fusion.judge: no LLM base URL configured")
    return GatewayEndpoint(
        base_url=base_url,
        api_key=_env_first("MAISTRO_LLM_API_KEY", "LITELLM_API_KEY", "LITELLM_MASTER_KEY"),
        timeout_s=timeout_s,
    )


async def _governed_judge_call(
    prompt: str,
    inputs: FusionJudgeIn,
    ctx: NodeContext,
    effects: Any,
    registry: Any,
    router: Any,
) -> list[dict[str, Any]]:
    """One governed model call through the canonical model-chat egress."""

    from maistro.capabilities.model_chat import MODEL_CHAT_CAPABILITY, ModelChatEgress
    from maistro.capabilities.providers.llm_gateway import ModelChatRequest
    from maistro.providers.registry import InMemoryProviderRegistry
    from maistro.providers.router import CostAwareRouter

    if effects is None:
        raise RuntimeError("fusion.judge: binding_id declared but no effect_context authority")
    if not inputs.binding_id.strip():
        raise RuntimeError("fusion.judge: governed call requires a binding_id")

    registry = registry if registry is not None else InMemoryProviderRegistry()
    router = router if router is not None else CostAwareRouter(registry)
    binding = await effects.bindings.resolve(
        inputs.binding_id,
        workspace_id=str(ctx.workspace_id or ""),
        project_id=str(ctx.project_id or ""),
        node_id=ctx.node_id,
        capability=MODEL_CHAT_CAPABILITY,
    )
    egress = ModelChatEgress(
        effects,
        registry=registry,
        router=router,
        endpoint=_judge_gateway_endpoint(timeout_s=120.0),
    )
    result = await egress.complete(
        binding=binding,
        run_id=ctx.run_id,
        node_run_id=ctx.node_run_id,
        attempt_id=ctx.attempt_id,
        effect_key=f"fusion.judge.judge:{ctx.node_id}:{ctx.run_id}",
        request=ModelChatRequest(
            model=inputs.model,
            messages=[
                {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            max_tokens=2048,
        ),
        actor_id=str(ctx.user_id or ""),
    )
    parsed = _parse_judge_response(_content_from_body(result.body))
    ranked = parsed["ranked_candidates"]
    return [entry for entry in ranked if isinstance(entry, dict)]


def _scored_candidates(
    raw_ranked: list[dict[str, Any]],
    lane_id_map: Mapping[str, str],
    candidates: list[dict[str, Any]],
) -> list[CandidateScore]:
    """Rebuild typed scores with real lane IDs (provenance) and stage-2 summaries."""

    test_summary_by_anon = {
        f"candidate_{i + 1}": candidate.get("test_results", {})
        for i, candidate in enumerate(candidates)
    }
    required_by_anon = {
        f"candidate_{i + 1}": _required_tests_passed(candidate)
        for i, candidate in enumerate(candidates)
    }
    scored: list[CandidateScore] = []
    for rank, entry in enumerate(raw_ranked, 1):
        anon_id = str(entry.get("candidate_id", f"candidate_{rank}"))
        lane_id = lane_id_map.get(anon_id, "unknown")
        candidate_lane_id = lane_id
        file_provenance = [
            FileProvenance(
                file_path=str(fp.get("file_path", "")),
                candidate_lane_id=candidate_lane_id,
                score=float(fp.get("score", 0.0)),
                rationale=str(fp.get("rationale", "")),
                hunks=list(fp.get("hunks", [])),
            )
            for fp in entry.get("file_provenance", [])
        ]
        test_results_summary = test_summary_by_anon.get(anon_id, {})
        scored.append(
            CandidateScore(
                candidate_id=anon_id,
                lane_id=lane_id,
                overall_score=float(entry.get("overall_score", 0.0)),
                file_provenance=file_provenance,
                test_results_summary=test_results_summary,
                # An anon id the judge invented that maps to no real candidate
                # counts as required-failing: it cannot outrank proven ones.
                required_tests_passed=required_by_anon.get(anon_id, False),
                rank=rank,
            )
        )
    return scored


def _apply_required_test_rule(
    ranked: list[CandidateScore],
    *,
    allow_override: bool,
) -> tuple[list[CandidateScore], bool]:
    """Rank with #2827's rule: failing required tests cannot outrank passing ones.

    Returns the ranked list and whether the rule was enforced (False when the
    rubric's explicit override applied).
    """

    if allow_override:
        ranked.sort(key=lambda c: (-c.overall_score, c.candidate_id))
    else:
        ranked.sort(key=lambda c: (not c.required_tests_passed, -c.overall_score, c.candidate_id))
    for i, candidate in enumerate(ranked):
        candidate.rank = i + 1
    return ranked, not allow_override


@register_node
class FusionJudgeNode(BaseNode[FusionJudgeIn, FusionJudgeOut]):
    kind: ClassVar[str] = "fusion.judge"
    kind_category: ClassVar = "sync.llm"
    input_schema: ClassVar[type[BaseModel]] = FusionJudgeIn
    output_schema: ClassVar[type[BaseModel]] = FusionJudgeOut
    cost_hint: ClassVar[float] = 10.0
    replay_semantics: ClassVar[ReplaySemantics] = ReplaySemantics.NON_RETRYABLE
    external_io: ClassVar[bool] = True
    display_name: ClassVar[str] = "Fusion: Blind Judge"
    description: ClassVar[str] = (
        "Governed model call with stated rubric (binding_id declared) or a "
        "deterministic offline ranking that reports fallback_used. Judge is blind "
        "to lane identity; returns scores and per-file provenance. A candidate "
        "with failing required tests cannot outrank a passing one unless the "
        "rubric allows it, and the output records which applied."
    )

    # Same authority wiring as llm.summarize: the Container's Provider registry
    # and cost-aware router, plus the effect context that owns Bindings.
    optional_authorities: ClassVar[Mapping[str, str]] = {
        "effect_context": "effect_context",
        "registry": "provider_registry",
        "router": "llm_router",
    }

    def __init__(
        self,
        *,
        effect_context: Any = None,
        registry: Any = None,
        router: Any = None,
    ) -> None:
        self._effects = effect_context
        self._registry = registry
        self._router = router

    async def _execute(self, inputs: FusionJudgeIn, ctx: NodeContext) -> FusionJudgeOut:
        anonymized, lane_id_map = _anonymized_candidates(inputs.candidates)
        prompt = _build_judge_prompt(anonymized, inputs.rubric_text)

        if inputs.binding_id.strip():
            raw_ranked = await _governed_judge_call(
                prompt, inputs, ctx, self._effects, self._registry, self._router
            )
            judge_model, fallback_used = inputs.model, False
        else:
            raw_ranked = _offline_ranking(inputs.candidates)
            judge_model, fallback_used = "", True

        ranked = _scored_candidates(raw_ranked, lane_id_map, inputs.candidates)
        rubric_used = inputs.rubric_id
        blind_judgment = inputs.blind_judge
        ranked, required_test_rule_enforced = _apply_required_test_rule(
            ranked, allow_override=inputs.allow_failing_required_to_outrank
        )

        return FusionJudgeOut(
            ranked_candidates=ranked,
            test_results=[
                dict(candidate["test_results"])
                for candidate in inputs.candidates
                if isinstance(candidate.get("test_results"), Mapping)
            ],
            judge_model=judge_model,
            rubric_used=rubric_used,
            blind_judgment=blind_judgment,
            fallback_used=fallback_used,
            required_test_rule_enforced=required_test_rule_enforced,
        )
