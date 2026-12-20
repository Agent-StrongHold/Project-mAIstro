"""Lineage: reconstruct a Run's full provenance from persisted objects only (M7-A6).

One queryable answer to "where did this artifact come from, and what was it
scored against": `run_lineage` projects a Run — its Graph snapshot identity,
every NodeRun and physical Attempt, and every persisted `RunEvalScore` — out
of a `RunStore`, `artifact_lineage` locates one artifact inside that
projection and returns the exact Attempt/NodeRun that produced it, and
`export_run_evidence_bundle` (Slice 1C, ADR-121626-c306 / SPEC-121626-52fd)
produces a lock-free read-only evidence bundle carrying lineage completeness,
verification reports, attempt retrospectives, honest cost telemetry (explicit
``"UNKNOWN"`` when absent, never coerced to ``0.0``), and a deterministic
Markdown summary.

Lineage is a **read model**. It mints no identity, holds no state, and never
writes or takes write locks: every fact it returns is a persisted object the
store already owned. The Goal and Rubric revisions a Run scored against are
read from the eval records themselves (each `RunEvalScore` names the exact
`goal_revision` and `rubric_revision` it applied), so the answer cannot drift
from the evidence — a Run with no eval records reports no rubric rather than a
remembered one.

Design Studio's inspector (#286, #773) and the M7-A6 proof
(`docs/product/M7-A6-DESIGN-LOOP-PROOF.md`) consume this module; neither
re-implements it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from maistro.runs.model import Attempt, RunEvalScore, evidence_values_equal
from maistro.runs.store import RunNotFound, RunStore

__all__ = [
    "UNKNOWN_COST",
    "ArtifactNotInRunLineage",
    "AttemptCostEvidence",
    "AttemptLineage",
    "NodeRunLineage",
    "RubricRevisionBinding",
    "RunEvidenceBundle",
    "RunLineage",
    "artifact_lineage",
    "export_run_evidence_bundle",
    "run_lineage",
]

UNKNOWN_COST: Literal["UNKNOWN"] = "UNKNOWN"
_VERIFICATION_REPORT_KEY = "builders_verification_report"
_ATTEMPT_RETRO_KEY = "builders_attempt_retro"
_PRE_EXECUTION_STATUSES = frozenset({"created", "queued"})


class ArtifactNotInRunLineage(KeyError):
    """No persisted Attempt result on the Run carries that artifact value."""


@dataclass(frozen=True, slots=True)
class AttemptLineage:
    """One physical Attempt in the lineage, with the eval records naming it."""

    attempt_id: str
    node_run_id: str
    ordinal: int
    status: str
    result: Any | None
    error: str | None
    eval_scores: tuple[RunEvalScore, ...]


@dataclass(frozen=True, slots=True)
class NodeRunLineage:
    """One logical node execution with its Attempts, oldest ordinal first.

    `node_id` is the minted identity the spine executed; `node_name` is the
    semantic name the Graph definition carried for it (empty when the
    definition named none) — the human-readable handle the proof and the
    inspector use.
    """

    node_run_id: str
    run_id: str
    node_id: str
    node_name: str
    ordinal: int
    status: str
    result: Any | None
    error: str | None
    attempts: tuple[AttemptLineage, ...]


@dataclass(frozen=True, slots=True)
class RubricRevisionBinding:
    """One (Goal revision, Rubric revision) pair the Run's eval evidence applied.

    Derived from the persisted eval records — never from caller memory — so
    a Run that scored against two Rubric revisions (the redirect pattern)
    reports both, and a Run that scored against none reports none.
    """

    goal_id: str
    goal_revision: int
    rubric_id: str
    rubric_revision: int


@dataclass(frozen=True, slots=True)
class RunLineage:
    """Everything one Run did, read back from the store that owns it."""

    run_id: str
    workspace_id: str
    project_id: str
    status: str
    graph_id: str
    graph_content_hash: str
    graph_definition_json: str
    node_runs: tuple[NodeRunLineage, ...]
    eval_scores: tuple[RunEvalScore, ...]
    rubric_bindings: tuple[RubricRevisionBinding, ...]

    def __repr__(self) -> str:
        """A stable, log-safe identity: the Run, its Graph, its rubric bindings."""
        bindings = ", ".join(
            f"{binding.rubric_id}@{binding.rubric_revision}" for binding in self.rubric_bindings
        )
        return (
            f"RunLineage(run_id={self.run_id!r}, graph_id={self.graph_id!r}, "
            f"status={self.status!r}, rubric_bindings=[{bindings}])"
        )

    def find_artifact(self, artifact: Any) -> tuple[NodeRunLineage, AttemptLineage]:
        """Locate an artifact value among the persisted Attempt results.

        Returns the (NodeRun, Attempt) whose terminal result carries the
        artifact (compared with the canonical evidence equality). Raises
        :class:`ArtifactNotInRunLineage` when no persisted Attempt on this
        Run produced it — the honest answer for an artifact the Run never
        made, and the guard against crediting an artifact to a memory the
        spine never recorded.
        """
        for node_run in self.node_runs:
            for attempt in node_run.attempts:
                if attempt.result is not None and _contains_evidence(attempt.result, artifact):
                    return node_run, attempt
        raise ArtifactNotInRunLineage(
            f"no Attempt result on run {self.run_id!r} carries this artifact"
        )


def _contains_evidence(haystack: Any, needle: Any) -> bool:
    """Whether the persisted evidence value contains the artifact value.

    A direct match, a list member, or a dict value/`result`-named entry —
    the shapes `AttemptResult.result` actually takes on the spine. A pydantic
    envelope is unwrapped first: the in-memory spine keeps live `NodeResult`
    objects whose `output` is the node's own BaseModel, where the SQL spine
    round-trips the same Attempt as plain JSON — one lineage answer, both
    stores (M7-A6).
    """
    if evidence_values_equal(haystack, needle):
        return True
    if isinstance(haystack, BaseModel):
        return _contains_evidence(haystack.model_dump(mode="json"), needle)
    if isinstance(haystack, dict):
        for value in haystack.values():
            if _contains_evidence(value, needle):
                return True
    if isinstance(haystack, (list, tuple)):
        for value in haystack:
            if _contains_evidence(value, needle):
                return True
    return False


async def run_lineage(store: RunStore, run_id: str) -> RunLineage:
    """Project one Run's complete lineage out of the store.

    Raises :class:`RunNotFound` for an unknown Run. Everything else is read
    from persisted rows: NodeRuns in ordinal order, each with its Attempts
    (ordinal order) and the eval scores naming that Attempt.
    """
    run = await store.get_run(run_id)
    if run is None:
        raise RunNotFound(run_id)
    node_names = _graph_node_names(run.graph.definition_json)
    eval_scores = tuple(
        sorted(await store.list_eval_scores(run_id), key=lambda s: (s.scored_at, s.eval_id))
    )
    scores_by_attempt: dict[str, list[RunEvalScore]] = {}
    for score in eval_scores:
        scores_by_attempt.setdefault(score.attempt_id, []).append(score)

    node_runs = await store.list_node_runs(run_id)
    lineage_nodes: list[NodeRunLineage] = []
    for node_run in sorted(node_runs, key=lambda n: n.ordinal):
        attempts = await store.list_attempts(node_run.node_run_id)
        lineage_attempts = tuple(
            AttemptLineage(
                attempt_id=attempt.attempt_id,
                node_run_id=attempt.node_run_id,
                ordinal=attempt.ordinal,
                status=attempt.status.value,
                result=attempt.result,
                error=attempt.error,
                eval_scores=tuple(scores_by_attempt.get(attempt.attempt_id, ())),
            )
            for attempt in sorted(attempts, key=lambda a: a.ordinal)
        )
        lineage_nodes.append(
            NodeRunLineage(
                node_run_id=node_run.node_run_id,
                run_id=node_run.run_id,
                node_id=node_run.node_id,
                node_name=node_names.get(node_run.node_id, ""),
                ordinal=node_run.ordinal,
                status=node_run.status.value,
                result=node_run.result,
                error=node_run.error,
                attempts=lineage_attempts,
            )
        )

    return RunLineage(
        run_id=run.run_id,
        workspace_id=run.workspace_id,
        project_id=run.project_id,
        status=run.status.value,
        graph_id=run.graph.graph_id,
        graph_content_hash=run.graph.content_hash,
        graph_definition_json=run.graph.definition_json,
        node_runs=tuple(lineage_nodes),
        eval_scores=eval_scores,
        rubric_bindings=tuple(_rubric_bindings(eval_scores)),
    )


def _graph_node_names(graph_definition_json: str) -> dict[str, str]:
    """The definition's node_id → semantic name map, for lineage display.

    Read from the Run's own Graph snapshot — the definition the Run executed —
    never from a caller-side template, so the names cannot drift from the
    persisted evidence. Unparsable definitions yield an empty map rather than
    inventing names.
    """
    try:
        definition = json.loads(graph_definition_json)
    except ValueError:
        return {}
    nodes = definition.get("nodes") if isinstance(definition, dict) else None
    if not isinstance(nodes, list):
        return {}
    names: dict[str, str] = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("node_id"), str):
            continue
        name = node.get("name")
        names[node["node_id"]] = name if isinstance(name, str) else ""
    return names


def _rubric_bindings(scores: tuple[RunEvalScore, ...]) -> list[RubricRevisionBinding]:
    seen: dict[tuple[str, int, str, int], RubricRevisionBinding] = {}
    for score in scores:
        key = (score.goal_id, score.goal_revision, score.rubric_id, score.rubric_revision)
        seen.setdefault(key, RubricRevisionBinding(*key))
    return sorted(seen.values(), key=lambda b: (b.rubric_revision, b.rubric_id, b.goal_revision))


async def artifact_lineage(
    store: RunStore, run_id: str, artifact: Any
) -> tuple[RunLineage, NodeRunLineage, AttemptLineage]:
    """Trace one artifact back through Attempt → NodeRun → Run in one call.

    The accepted-artifact query of the M7 proof: from the artifact a fence
    accept cited to the physical Attempt that produced it, the logical
    NodeRun that owns that Attempt, and the Run's full lineage (Graph,
    Goal revisions, Rubric revisions, every eval record).
    """
    lineage = await run_lineage(store, run_id)
    node_run, attempt = lineage.find_artifact(artifact)
    return lineage, node_run, attempt


# ── Lock-free evidence bundle export (Slice 1C / ADR-121626-c306) ────────────


@dataclass(frozen=True, slots=True)
class AttemptCostEvidence:
    """Honest per-attempt cost and token usage; missing values stay ``"UNKNOWN"``."""

    attempt_id: str
    node_run_id: str
    cost_usd: float | Literal["UNKNOWN"]
    input_tokens: int | Literal["UNKNOWN"]
    output_tokens: int | Literal["UNKNOWN"]
    total_tokens: int | Literal["UNKNOWN"]
    model: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "attempt_id": self.attempt_id,
            "node_run_id": self.node_run_id,
            "cost_usd": self.cost_usd,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "model": self.model,
        }


@dataclass(frozen=True, slots=True)
class RunEvidenceBundle:
    """Lock-free read-only evidence bundle projected from canonical RunStore."""

    run_id: str
    workspace_id: str
    project_id: str
    status: str
    graph_id: str
    graph_content_hash: str
    node_run_count: int
    attempt_count: int
    complete: bool
    missing: tuple[str, ...]
    total_cost_usd: float | Literal["UNKNOWN"]
    cost_records: tuple[AttemptCostEvidence, ...]
    verification_reports: tuple[dict[str, Any], ...]
    attempt_retros: tuple[dict[str, Any], ...]
    eval_scores: tuple[dict[str, Any], ...]
    rubric_bindings: tuple[dict[str, Any], ...]
    node_runs: tuple[dict[str, Any], ...]
    summary_md: str

    def as_dict(self) -> dict[str, Any]:
        """Serialize the evidence bundle to a JSON-compatible dictionary."""
        return {
            "run_id": self.run_id,
            "workspace_id": self.workspace_id,
            "project_id": self.project_id,
            "status": self.status,
            "graph_id": self.graph_id,
            "graph_content_hash": self.graph_content_hash,
            "node_run_count": self.node_run_count,
            "attempt_count": self.attempt_count,
            "complete": self.complete,
            "missing": list(self.missing),
            "total_cost_usd": self.total_cost_usd,
            "cost_records": [record.as_dict() for record in self.cost_records],
            "verification_reports": [dict(report) for report in self.verification_reports],
            "attempt_retros": [dict(retro) for retro in self.attempt_retros],
            "eval_scores": [dict(score) for score in self.eval_scores],
            "rubric_bindings": [dict(binding) for binding in self.rubric_bindings],
            "node_runs": [dict(nr) for nr in self.node_runs],
            "summary_md": self.summary_md,
        }


def _extract_result_metadata(result: Any) -> dict[str, Any]:
    """Read metadata dict from a persisted Attempt result (NodeResult or JSON dict)."""
    if isinstance(result, BaseModel):
        dumped = result.model_dump(mode="json")
        meta = dumped.get("metadata") if isinstance(dumped, Mapping) else None
        return dict(meta) if isinstance(meta, Mapping) else {}
    if isinstance(result, Mapping):
        meta = result.get("metadata")
        return dict(meta) if isinstance(meta, Mapping) else {}
    return {}


def _parse_float_or_unknown(value: Any) -> float | Literal["UNKNOWN"]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return UNKNOWN_COST
    return float(value)


def _parse_int_or_unknown(value: Any) -> int | Literal["UNKNOWN"]:
    if isinstance(value, bool) or not isinstance(value, int):
        return UNKNOWN_COST
    return value


def _positive_result_tokens(result: Any) -> int | None:
    if isinstance(result, BaseModel):
        tokens_used = getattr(result, "tokens_used", None)
    elif isinstance(result, Mapping):
        tokens_used = result.get("tokens_used")
    else:
        return None
    if isinstance(tokens_used, int) and not isinstance(tokens_used, bool) and tokens_used > 0:
        return tokens_used
    return None


def _clean_optional_model(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _extract_cost_evidence(
    attempt: Attempt,
    metadata: Mapping[str, Any],
) -> AttemptCostEvidence:
    metrics = attempt.metrics if isinstance(attempt.metrics, Mapping) else {}
    raw_cost = metrics.get("cost_usd", metrics.get("cost", metadata.get("cost_usd")))
    raw_in = metrics.get("input_tokens", metadata.get("input_tokens"))
    raw_out = metrics.get("output_tokens", metadata.get("output_tokens"))
    raw_total = metrics.get("total_tokens", metadata.get("total_tokens"))
    if raw_total is None:
        raw_total = _positive_result_tokens(attempt.result)
    model = _clean_optional_model(metrics.get("model", metadata.get("model")))
    return AttemptCostEvidence(
        attempt_id=attempt.attempt_id,
        node_run_id=attempt.node_run_id,
        cost_usd=_parse_float_or_unknown(raw_cost),
        input_tokens=_parse_int_or_unknown(raw_in),
        output_tokens=_parse_int_or_unknown(raw_out),
        total_tokens=_parse_int_or_unknown(raw_total),
        model=model,
    )


def _aggregate_total_cost(
    cost_records: tuple[AttemptCostEvidence, ...],
) -> float | Literal["UNKNOWN"]:
    if not cost_records:
        return UNKNOWN_COST
    total = 0.0
    for record in cost_records:
        if record.cost_usd == UNKNOWN_COST:
            return UNKNOWN_COST
        total += float(record.cost_usd)
    return round(total, 6)


def _missing_node_run_entries(
    lineage: RunLineage,
    declared_node_ids: set[str],
) -> list[str]:
    missing: list[str] = []
    if not lineage.node_runs and lineage.status not in _PRE_EXECUTION_STATUSES:
        missing.append("node_runs")
    for nr in lineage.node_runs:
        if not nr.attempts:
            missing.append(f"node_run_attempts:{nr.node_run_id}")
        if declared_node_ids and nr.node_id not in declared_node_ids:
            missing.append(f"graph_node:{nr.node_id}")
    return missing


def _check_lineage_completeness(
    lineage: RunLineage,
    declared_node_ids: set[str],
    known_attempt_ids: set[str],
) -> tuple[bool, tuple[str, ...]]:
    missing: list[str] = []
    if not lineage.graph_content_hash.strip() or not _is_valid_json_object(
        lineage.graph_definition_json
    ):
        missing.append("graph_snapshot")
    missing.extend(_missing_node_run_entries(lineage, declared_node_ids))
    missing.extend(
        f"eval_score_attempt:{score.eval_id}"
        for score in lineage.eval_scores
        if score.attempt_id not in known_attempt_ids
    )
    return (len(missing) == 0), tuple(missing)


def _is_valid_json_object(raw: str) -> bool:
    try:
        parsed = json.loads(raw)
    except ValueError:
        return False
    return isinstance(parsed, dict)


def _render_evidence_summary_md(
    *,
    lineage: RunLineage,
    complete: bool,
    missing: tuple[str, ...],
    total_cost_usd: float | Literal["UNKNOWN"],
    verification_reports: tuple[dict[str, Any], ...],
    attempt_retros: tuple[dict[str, Any], ...],
) -> str:
    cost_display = (
        UNKNOWN_COST if total_cost_usd == UNKNOWN_COST else f"${float(total_cost_usd):.6f}"
    )
    completeness_display = "complete" if complete else f"incomplete ({', '.join(missing)})"
    lines = [
        f"# Run Evidence Bundle: {lineage.run_id}",
        "",
        f"- **Workspace:** `{lineage.workspace_id}`",
        f"- **Project:** `{lineage.project_id}`",
        f"- **Status:** `{lineage.status}`",
        f"- **Graph:** `{lineage.graph_id}` (`{lineage.graph_content_hash}`)",
        f"- **Lineage:** {completeness_display}",
        f"- **Total Cost (USD):** `{cost_display}`",
        f"- **NodeRuns:** {len(lineage.node_runs)}",
        f"- **Eval Scores:** {len(lineage.eval_scores)}",
    ]

    if verification_reports:
        lines.extend(["", "## Verification Verdicts"])
        for report in verification_reports:
            verdict = report.get("verdict", "UNKNOWN")
            tampered = bool(report.get("tampered", False))
            attempt_id = report.get("attempt_id", "")
            lines.append(f"- Attempt `{attempt_id}`: `{verdict}` (tampered={tampered})")

    if attempt_retros:
        lines.extend(["", "## Attempt Retrospectives"])
        for retro in attempt_retros:
            attempt_id = retro.get("attempt_id", "")
            source = retro.get("source", "mined")
            outcome = retro.get("outcome", "")
            lines.append(f"- Attempt `{attempt_id}` (`{source}`, outcome=`{outcome}`)")

    return "\n".join(lines)


def _project_attempt_row(attempt: Attempt) -> dict[str, Any]:
    lease = attempt.execution_lease
    return {
        "attempt_id": attempt.attempt_id,
        "node_run_id": attempt.node_run_id,
        "ordinal": attempt.ordinal,
        "status": attempt.status.value,
        "runtime_id": attempt.runtime_id,
        "started_at": attempt.started_at.isoformat() if attempt.started_at is not None else None,
        "finished_at": attempt.finished_at.isoformat() if attempt.finished_at is not None else None,
        "error": attempt.error,
        "lease_issued_at": lease.issued_at.isoformat() if lease is not None else None,
        "lease_expires_at": (
            lease.expires_at.isoformat()
            if lease is not None and lease.expires_at is not None
            else None
        ),
    }


def _collect_attempt_evidence(
    node_run: NodeRunLineage,
    attempts: list[Attempt],
) -> tuple[
    list[AttemptCostEvidence],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    costs: list[AttemptCostEvidence] = []
    verifications: list[dict[str, Any]] = []
    retros: list[dict[str, Any]] = []
    attempt_rows: list[dict[str, Any]] = []

    for attempt in sorted(attempts, key=lambda a: a.ordinal):
        metadata = _extract_result_metadata(attempt.result)
        costs.append(_extract_cost_evidence(attempt, metadata))
        attempt_rows.append(_project_attempt_row(attempt))

        raw_report = metadata.get(_VERIFICATION_REPORT_KEY) or metadata.get("verification_report")
        if isinstance(raw_report, Mapping):
            verifications.append(
                {
                    **dict(raw_report),
                    "node_run_id": node_run.node_run_id,
                    "attempt_id": attempt.attempt_id,
                }
            )

        raw_retro = metadata.get(_ATTEMPT_RETRO_KEY) or metadata.get("attempt_retro")
        if isinstance(raw_retro, Mapping):
            retros.append(
                {
                    **dict(raw_retro),
                    "node_run_id": node_run.node_run_id,
                    "attempt_id": attempt.attempt_id,
                }
            )

    return costs, verifications, retros, attempt_rows


async def export_run_evidence_bundle(store: RunStore, run_id: str) -> RunEvidenceBundle:
    """Export a lock-free read-only evidence bundle for one canonical Run.

    Reuses :func:`run_lineage` and reads persisted ``Run``, ``NodeRun``,
    ``Attempt``, and ``RunEvalScore`` rows without taking any write lock.
    Missing cost telemetry is reported explicitly as ``"UNKNOWN"`` and never
    coerced to ``0.0``.
    """
    lineage = await run_lineage(store, run_id)
    declared_node_ids = set(_graph_node_names(lineage.graph_definition_json))

    cost_records: list[AttemptCostEvidence] = []
    verification_reports: list[dict[str, Any]] = []
    attempt_retros: list[dict[str, Any]] = []
    projected_node_runs: list[dict[str, Any]] = []
    known_attempt_ids: set[str] = set()

    for nr in lineage.node_runs:
        attempts = await store.list_attempts(nr.node_run_id)
        for attempt in attempts:
            known_attempt_ids.add(attempt.attempt_id)
        nr_costs, nr_verifications, nr_retros, nr_attempt_rows = _collect_attempt_evidence(
            nr, attempts
        )
        cost_records.extend(nr_costs)
        verification_reports.extend(nr_verifications)
        attempt_retros.extend(nr_retros)
        projected_node_runs.append(
            {
                "node_run_id": nr.node_run_id,
                "node_id": nr.node_id,
                "node_name": nr.node_name,
                "ordinal": nr.ordinal,
                "status": nr.status,
                "error": nr.error,
                "attempts": nr_attempt_rows,
            }
        )

    complete, missing = _check_lineage_completeness(lineage, declared_node_ids, known_attempt_ids)
    costs_tuple = tuple(cost_records)
    verifications_tuple = tuple(verification_reports)
    retros_tuple = tuple(attempt_retros)
    total_cost_usd = _aggregate_total_cost(costs_tuple)
    eval_scores_tuple = tuple(score.model_dump(mode="json") for score in lineage.eval_scores)
    rubric_bindings_tuple = tuple(
        {
            "goal_id": b.goal_id,
            "goal_revision": b.goal_revision,
            "rubric_id": b.rubric_id,
            "rubric_revision": b.rubric_revision,
        }
        for b in lineage.rubric_bindings
    )
    summary_md = _render_evidence_summary_md(
        lineage=lineage,
        complete=complete,
        missing=missing,
        total_cost_usd=total_cost_usd,
        verification_reports=verifications_tuple,
        attempt_retros=retros_tuple,
    )

    return RunEvidenceBundle(
        run_id=lineage.run_id,
        workspace_id=lineage.workspace_id,
        project_id=lineage.project_id,
        status=lineage.status,
        graph_id=lineage.graph_id,
        graph_content_hash=lineage.graph_content_hash,
        node_run_count=len(lineage.node_runs),
        attempt_count=len(known_attempt_ids),
        complete=complete,
        missing=missing,
        total_cost_usd=total_cost_usd,
        cost_records=costs_tuple,
        verification_reports=verifications_tuple,
        attempt_retros=retros_tuple,
        eval_scores=eval_scores_tuple,
        rubric_bindings=rubric_bindings_tuple,
        node_runs=tuple(projected_node_runs),
        summary_md=summary_md,
    )
