"""Phase 5 — Signal #3: eval-judge as an INTERNAL maistro agent.

This is NOT a Claude Code subagent. It's a service that builds a
rubric-scoring prompt and sends it through the governed model egress using
an explicitly configured evaluator Binding.

Scoring contract (the LLM is asked for JSON):

    {
      "score": 0-100,
      "rationale": "short paragraph",
      "topology_proposal": null | {
          "kind": "swap_node_kind" | "add_node" | "drop_node" | "tune_param",
          "target_node_id": "<node_id>",
          "from_value": "<old>",
          "to_value": "<new>",
          "expected_improvement": "short rationale"
      }
    }

The verdict is persisted to stores.eval_verdicts keyed by run_id. The
optimizer (Phase 6) reads these to drive auto-apply / propose-only
mutations, gated by edit_lock.is_locked() per the IRON rule.

External-call safety: every LLM/parsing failure produces a structured
verdict with status='error' rather than raising. The Daily Report path
+ the manual trigger both stay green even if eval-judge is misconfigured.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

#: Version of the evaluator contract that produced a verdict. Every persisted
#: verdict records this so a proposal derived from it binds the exact evaluator
#: that authored the evidence — a proposal's provenance chain is proposal id →
#: verdict run_id → evaluator version (#861).
EVAL_JUDGE_VERSION = "eval-judge/1"


_RUBRIC = (
    "You are eval-judge: a strict, evidence-based reviewer of an AI agent's "
    "DAG run. Score this run on a 0-100 scale where:\n"
    "  90-100: nailed it — high-signal output, all nodes succeeded, "
    "user-visible value delivered\n"
    "  70-89: good — minor inefficiencies but the output is correct + usable\n"
    "  50-69: marginal — output is partially useful; clear topology improvements exist\n"
    "  0-49:  poor — wrong, irrelevant, or actively misleading output\n"
    "\n"
    "Optionally propose ONE concrete topology mutation that would "
    "demonstrably improve a future run of this DAG. Topology proposals "
    "can: add a node, remove a node, reorder nodes, add/remove edges, "
    "swap a node's model, or rewrite a node's prompt.\n"
    "\n"
    "Reply with ONLY a JSON object matching this schema, no prose around it:\n"
    "{\n"
    '  "score": <int 0-100>,\n'
    '  "rationale": <string>,\n'
    '  "topology_proposal": null | {\n'
    '      "kind": "add_node" | "drop_node" | "reorder" | "add_edge" | "remove_edge" | "tune_edge_weight" | "set_edge_condition" | "swap_model" | "rewrite_prompt" | "change_schema" | "change_temperature" | "change_max_tokens" | "change_strategy" | "change_max_cycles" | "change_entry" | "rename_node" | "change_role",\n'
    '      "target_node_id": <string>,\n'
    '      "from_value": <string>,\n'
    '      "to_value": <string>,\n'
    '      "expected_improvement": <string>\n'
    "  }\n"
    "}"
)


def _build_evidence_payload(
    run_record: Any,
    feedback_outcomes: list[Any] | None = None,
) -> dict[str, Any]:
    """Pack a finished DurableRunRecord + optional user thumbs into the
    evidence dict that the LLM rubric prompt consumes."""
    if run_record is None:
        return {}

    node_records = getattr(run_record, "node_records", None) or []
    nodes_summary = []
    for nr in node_records:
        nodes_summary.append(
            {
                "node_id": str(getattr(nr, "node_id", "") or ""),
                "kind": str(getattr(nr, "kind", "") or ""),
                "phase": str(getattr(nr, "phase", "") or "").split(".")[-1],
                "latency_ms": int(getattr(nr, "latency_ms", 0) or 0),
                "tokens_in": int(getattr(nr, "tokens_in", 0) or 0),
                "tokens_out": int(getattr(nr, "tokens_out", 0) or 0),
                "error_code": getattr(nr, "error_code", None),
                "error_message": getattr(nr, "error_message", None),
            }
        )

    feedback_summary = []
    for fo in feedback_outcomes or []:
        if not getattr(fo, "thumb", "") or getattr(fo, "dag_run_id", "") != getattr(
            run_record, "run_id", ""
        ):
            continue
        feedback_summary.append(
            {
                "thumb": fo.thumb,
                "comment": fo.thumb_comment,
                "node_id": fo.node_id,
            }
        )

    return {
        "run_id": str(getattr(run_record, "run_id", "") or ""),
        "dag_id": str(getattr(run_record, "dag_id", "") or ""),
        "status": str(getattr(run_record, "status", "") or "").split(".")[-1],
        "node_records": nodes_summary,
        "user_feedback": feedback_summary,
    }


def _parse_verdict(raw: str) -> dict[str, Any]:
    """Extract a JSON verdict object from `raw`.

    The LLM SHOULD return JSON-only, but some models prepend prose; this
    helper strips ```json fences + leading/trailing text. Returns
    {"status": "error", "detail": ...} on any parse failure.
    """
    if not raw or not raw.strip():
        return {"status": "error", "detail": "eval-judge returned empty response"}

    # Strip code fences ```json … ```
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    candidate = fenced.group(1) if fenced else raw

    # Try direct json.loads first.
    try:
        return json.loads(candidate)
    except (TypeError, ValueError):
        pass

    # Last-ditch: find the first {...} block.
    obj_match = re.search(r"(\{.*\})", candidate, re.DOTALL)
    if obj_match is None:
        return {
            "status": "error",
            "detail": "eval-judge response not parseable as JSON",
        }
    try:
        return json.loads(obj_match.group(1))
    except (TypeError, ValueError) as exc:
        return {
            "status": "error",
            "detail": f"eval-judge JSON parse failed: {type(exc).__name__}",
        }


def _validate_verdict(parsed: dict[str, Any]) -> dict[str, Any]:
    """Coerce + range-check the parsed verdict. Always returns a valid
    shape — out-of-range scores get clamped, missing fields filled."""
    if parsed.get("status") == "error":
        return parsed

    try:
        score = int(parsed.get("score", 0))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(100, score))

    rationale = str(parsed.get("rationale") or "")
    proposal = parsed.get("topology_proposal")
    if proposal is not None and not isinstance(proposal, dict):
        proposal = None
    if isinstance(proposal, dict):
        # Strip unknown keys; keep only the contracted ones.
        allowed = {"kind", "target_node_id", "from_value", "to_value", "expected_improvement"}
        proposal = {k: proposal.get(k) for k in allowed if proposal.get(k) is not None}

    return {
        "score": score,
        "rationale": rationale,
        "topology_proposal": proposal,
        "status": "ok",
    }


async def score_run(
    run_record: Any,
    *,
    feedback_outcomes: list[Any] | None = None,
    llm_call: Callable[..., Awaitable[str]] | None = None,
    persist: bool = True,
    now: datetime | None = None,
    actor_id: str = "",
    workspace_id: str = "",
    canonical_run_id: str = "",
) -> dict[str, Any]:
    """Run the eval-judge on a finished DurableRunRecord.

    Returns the verdict dict (with status='ok' or status='error') and
    optionally persists it to stores.eval_verdicts under the run_id key.

    Parameters
    ----------
    run_record : object with `.run_id`, `.dag_id`, `.status`, `.node_records`
    feedback_outcomes : optional list of Outcome rows from the thumbs API,
        already filtered to relevant outcomes
    llm_call : async callable accepting `messages=[...], model=...` and
        returning a string. If None, uses the configured governed evaluator.
    persist : if True, writes the verdict to stores.eval_verdicts
    now : test seam for the timestamp
    actor_id : canonical principal that authorized this scoring effect
        (empty when the caller — e.g. the Daily Report scheduler — is not
        acting for an HTTP principal). Persisted as the verdict's
        `scored_by` provenance (#2470).
    workspace_id : canonical Workspace the scored Run is filed in
    canonical_run_id : the canonical Run id the evidence is about; recorded
        on the verdict so improvement evidence is tied to the canonical Run
        identity, not a projection alias (#2470).

    Dedupe (#2470): concurrent authorized score requests for one logical run
    share a single in-flight invocation (one paid model effect); a restart
    resets the in-flight registry implicitly, and the persisted verdict's
    evidence guard below is what makes a post-restart retry free. Callers on
    a different event loop than the in-flight leader issue their own
    invocation — the store-level guard, not the registry, decides what lands.
    """
    if run_record is None:
        raise ValueError("run_record is required")
    if llm_call is None and (not canonical_run_id.strip() or not workspace_id.strip()):
        return {
            "status": "error",
            "detail": "eval-judge requires canonical_run_id and workspace_id",
        }

    if not persist:
        return await _score_run_once(
            run_record,
            feedback_outcomes=feedback_outcomes,
            llm_call=llm_call,
            persist=False,
            now=now,
            actor_id=actor_id,
            workspace_id=workspace_id,
            canonical_run_id=canonical_run_id,
        )

    run_id = str(getattr(run_record, "run_id", "") or "")
    leader = _score_inflight.get(run_id) if run_id else None
    if leader is not None and leader.get_loop() is asyncio.get_running_loop():
        # One logical scoring effect per run: joiners await the leader's
        # invocation instead of issuing a second paid model call. The await
        # is shielded: a joiner's own cancellation must not propagate into
        # the shared invocation (Task.cancel() cancels the awaited task),
        # which would cancel the leader and every other joiner and leave
        # the evidence store empty after a started model call.
        return await asyncio.shield(leader)
    if leader is None and run_id:
        task = asyncio.create_task(
            _score_run_once(
                run_record,
                feedback_outcomes=feedback_outcomes,
                llm_call=llm_call,
                persist=True,
                now=now,
                actor_id=actor_id,
                workspace_id=workspace_id,
                canonical_run_id=canonical_run_id,
            )
        )
        _score_inflight[run_id] = task

        def _release(t: asyncio.Task[dict[str, Any]] = task, rid: str = run_id) -> None:
            # Retain the registry entry until the scoring task itself
            # finishes: this caller may be cancelled mid-await while the
            # shared task keeps running, and later callers must still join
            # it rather than start a second paid invocation.
            if _score_inflight.get(rid) is t:
                _score_inflight.pop(rid, None)

        task.add_done_callback(_release)
        # Shielded as above: cancelling this caller must not cancel the
        # shared scoring task other callers have joined.
        return await asyncio.shield(task)
    return await _score_run_once(
        run_record,
        feedback_outcomes=feedback_outcomes,
        llm_call=llm_call,
        persist=True,
        now=now,
        actor_id=actor_id,
        workspace_id=workspace_id,
        canonical_run_id=canonical_run_id,
    )


#: One in-flight scoring invocation per run id (#2470). Process memory: a
#: restart drops it, which is exactly the chosen semantics — after a restart
#: the persisted-verdict guard (not the registry) dedupes.
_score_inflight: dict[str, asyncio.Task[dict[str, Any]]] = {}


def reset_score_dedupe_for_tests() -> None:
    """Clear the single-flight registry (test seam for restart simulation)."""
    _score_inflight.clear()


def is_valid_verdict(verdict: Any) -> bool:
    """A scored verdict that may serve as improvement evidence.

    Only `status == "ok"` rows count: error rows are a scoring attempt's
    receipt, not evidence about the run.
    """
    return isinstance(verdict, dict) and verdict.get("status") == "ok"


async def _score_run_once(
    run_record: Any,
    *,
    feedback_outcomes: list[Any] | None,
    llm_call: Callable[..., Awaitable[str]] | None,
    persist: bool,
    now: datetime | None,
    actor_id: str,
    workspace_id: str,
    canonical_run_id: str,
) -> dict[str, Any]:
    if llm_call is None:
        # Import lazily so tests can override without the heavy settings hop.
        try:
            from services.graph_runner import _build_llm_call

            llm_call = _build_llm_call()
        except Exception as exc:
            logger.warning("eval_judge_llm_unavailable: %s", exc)
            verdict = {
                "status": "error",
                "detail": f"LLM client unavailable: {type(exc).__name__}",
            }
            if persist:
                _persist(
                    run_record,
                    verdict,
                    now=now,
                    actor_id=actor_id,
                    workspace_id=workspace_id,
                    canonical_run_id=canonical_run_id,
                )
            return verdict

        def _release(
            t: asyncio.Task[dict[str, Any]] = task,
            rid: str | tuple[str, str, str, str] = inflight_key,
        ) -> None:
            # Retain the registry entry until the scoring task itself
            # finishes: this caller may be cancelled mid-await while the
            # shared task keeps running, and later callers must still join
            # it rather than start a second paid invocation.
            if _score_inflight.get(rid) is t:
                _score_inflight.pop(rid, None)

        task.add_done_callback(_release)
        # Shielded as above: cancelling this caller must not cancel the
        # shared scoring task other callers have joined.
        return await asyncio.shield(task)
    return await _score_run_once(
        run_record,
        feedback_outcomes=feedback_outcomes,
        llm_call=llm_call,
        persist=True,
        now=now,
        actor_id=actor_id,
        workspace_id=workspace_id,
        canonical_run_id=canonical_run_id,
    )


#: One in-flight scoring invocation per Run/scope/actor (#2470). Process memory: a
#: restart drops it, which is exactly the chosen semantics — after a restart
#: the persisted-verdict guard (not the registry) dedupes.
_score_inflight: dict[str | tuple[str, str, str, str], asyncio.Task[dict[str, Any]]] = {}


def reset_score_dedupe_for_tests() -> None:
    """Clear the single-flight registry (test seam for restart simulation)."""
    _score_inflight.clear()


def is_valid_verdict(verdict: Any) -> bool:
    """A scored verdict that may serve as improvement evidence.

    Only `status == "ok"` rows count: error rows are a scoring attempt's
    receipt, not evidence about the run.
    """
    return isinstance(verdict, dict) and verdict.get("status") == "ok"


class EvaluatorAuthorityError(RuntimeError):
    """Evaluator identity or Binding authority is absent or mismatched."""


async def _governed_judge_call(
    *, messages: list[dict[str, Any]], run_id: str, workspace_id: str, actor_id: str
) -> str:
    from maistro.capabilities.binding_store import (
        BindingResolutionError,
        resolve_run_scoped_binding,
    )
    from maistro.capabilities.model_chat import ModelChatEgress
    from maistro.capabilities.providers.llm_gateway import MODEL_CHAT_CAPABILITY, ModelChatRequest
    from maistro.observability.correlation import bind_run_scoped
    from services.engine import get_engine
    from services.governed_model import _runtime

    container = getattr(get_engine().agent_port, "container", None)
    if container is None:
        raise EvaluatorAuthorityError("canonical evaluator runtime unavailable")
    binding_id = str(getattr(container.config, "evaluator_binding", "") or "").strip()
    if not binding_id:
        raise EvaluatorAuthorityError("no evaluator binding configured")
    run_store = getattr(container, "run_store", None)
    run = await run_store.get_run(run_id) if run_store is not None else None
    if run is None:
        raise EvaluatorAuthorityError("canonical scored Run not found")
    if run.workspace_id != workspace_id:
        raise EvaluatorAuthorityError("scored Run belongs to a different Workspace")
    try:
        binding = await resolve_run_scoped_binding(
            container.capability_effects.bindings,
            binding_id,
            workspace_id=workspace_id,
            project_id=run.project_id,
            capability=MODEL_CHAT_CAPABILITY,
        )
    except BindingResolutionError as exc:
        raise EvaluatorAuthorityError(f"evaluator binding refused: {exc}") from exc
    runtime = _runtime()
    egress = ModelChatEgress(
        runtime.effects, registry=runtime.registry, router=runtime.router, endpoint=runtime.endpoint
    )
    with bind_run_scoped(
        run_id=run_id, workspace_id=workspace_id, project_id=run.project_id, actor_id=actor_id
    ):
        result = await egress.complete(
            binding=binding,
            run_id=run_id,
            effect_key="eval-judge",
            request=ModelChatRequest(model="", messages=messages, temperature=0.2),
            actor_id=actor_id,
        )
    try:
        content = result.body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("evaluator response has no message content") from exc
    if not isinstance(content, str):
        raise RuntimeError("evaluator response content is not text")
    return content


async def _score_run_once(
    run_record: Any,
    *,
    feedback_outcomes: list[Any] | None,
    llm_call: Callable[..., Awaitable[str]] | None,
    persist: bool,
    now: datetime | None,
    actor_id: str,
    workspace_id: str,
    canonical_run_id: str,
) -> dict[str, Any]:
    evidence = _build_evidence_payload(run_record, feedback_outcomes)
    messages = [
        {"role": "system", "content": _RUBRIC},
        {"role": "user", "content": json.dumps(evidence, default=str)},
    ]
    try:
        if llm_call is None:
            raw = await _governed_judge_call(
                messages=messages,
                run_id=canonical_run_id,
                workspace_id=workspace_id,
                actor_id=actor_id,
            )
        else:
            raw = await llm_call(messages=messages, temperature=0.2)
    except EvaluatorAuthorityError as exc:
        return {"status": "error", "detail": str(exc)}
    except Exception as exc:
        logger.warning("eval_judge_llm_call_failed: %s", exc)
        verdict = {
            "status": "error",
            "detail": f"LLM call raised: {type(exc).__name__}",
        }
        if persist:
            _persist(
                run_record,
                verdict,
                now=now,
                actor_id=actor_id,
                workspace_id=workspace_id,
                canonical_run_id=canonical_run_id,
            )
        return verdict

    parsed = _parse_verdict(raw)
    verdict = _validate_verdict(parsed)
    if persist:
        _persist(
            run_record,
            verdict,
            now=now,
            actor_id=actor_id,
            workspace_id=workspace_id,
            canonical_run_id=canonical_run_id,
        )
    return verdict


def _persist(
    run_record: Any,
    verdict: dict[str, Any],
    *,
    now: datetime | None = None,
    actor_id: str = "",
    workspace_id: str = "",
    canonical_run_id: str = "",
) -> None:
    import stores

    run_id = str(getattr(run_record, "run_id", "") or "")
    if not run_id:
        return
    if is_valid_verdict(stores.eval_verdicts.get(run_id)) and not is_valid_verdict(verdict):
        # Evidence protection (#2470): a valid verdict is terminal evidence
        # for this Run's evaluation. A later failing, unparseable or
        # unavailable scoring attempt must never replace it with an error or
        # unknown row — the optimizer ranks improvement proposals on this
        # store, so a silent downgrade would poison shared evidence.
        return
    payload = dict(verdict)
    payload["run_id"] = run_id
    payload["dag_id"] = str(getattr(run_record, "dag_id", "") or "")
    payload["project_id"] = str(getattr(run_record, "project_id", "") or "")
    payload["evaluator_version"] = EVAL_JUDGE_VERSION
    if canonical_run_id:
        payload["canonical_run_id"] = canonical_run_id
    if workspace_id:
        payload["workspace_id"] = workspace_id
    if actor_id:
        payload["scored_by"] = actor_id
    payload["scored_at"] = (now or datetime.now(UTC)).isoformat()
    stores.eval_verdicts[run_id] = payload


def get_verdict(run_id: str) -> dict[str, Any] | None:
    import stores

    return stores.eval_verdicts.get(run_id)
