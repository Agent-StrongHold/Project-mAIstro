"""Autonomous exploratory RSI runs: assemble the HTR loop into a launchable driver.

This is the *auto-experimentation* variant of RSI — distinct from directed
cleanup runs. `HtrCoordinator` grows a `HypothesisTree`; each cycle a CLI coding
agent (opencode by default, via `apply_agents`) attempts one hypothesis against
a fresh checkout, and *differential workspace probes* (`RsiCycleConfig
.benchmark_commands`) measure what the patch actually did; the Elo tournament
keeps or prunes the branch. Every diff is Warden-quarantined before it may leave
the sandbox as a PR, and every cycle is appended to a JSONL audit log.

Launch (inside an sbx sandbox or any environment with the agent binary):

    maistro-rsi-autorun --repo <url> --test-command "pytest -q" \
        --benchmark "lint=ruff check -q . && echo 1.0 || echo 0.0" --cycles 5
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import contextlib
import json
import os
import re
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import structlog

from maistro.capabilities.providers.llm_gateway import (
    GatewayEndpoint,
    LlmGatewayProvider,
    ModelChatRequest,
    execute_model_chat,
)
from maistro.config.settings import get_settings
from maistro.quota.tracker import InMemoryQuotaTracker
from maistro.security.outbound import configure_outbound_policy
from maistro.security.warden.detector import Warden
from maistro_evolve.tournament import EloTournament
from maistro_evolve.types import DAGTopology, EvalWeights, NodeGenome, PipelineGenome
from maistro_rsi.apply_agents import OPENCODE_TEMPLATE, ApplyPatchError, command_apply_patch
from maistro_rsi.canonical_provenance import CanonicalCycleRecord, RsiCycleProvenance
from maistro_rsi.canonical_wiring import wire_canonical_rsi
from maistro_rsi.coordinator import (
    CoordinatorResult,
    ExecutionReport,
    ExecutorFn,
    HtrContext,
    HtrCoordinator,
    HypothesisProposer,
    report_from_cycle_result,
)
from maistro_rsi.harvest_boundary import HarvestCorrelation, WardenHarvestBoundary
from maistro_rsi.htr import (
    FrontierExhausted,
    HypothesisEvidence,
    HypothesisNode,
    HypothesisTree,
)
from maistro_rsi.intervention import (
    Intervention,
    InterventionConfig,
    InterventionPolicy,
    LineageReviewContext,
    LineageReviewer,
    ObjectiveParked,
    ReseedDirection,
    template_lineage_reviewer,
)
from maistro_rsi.protocols import ApplyPatchFn
from maistro_rsi.quarantine import QuarantineVerdict, quarantine_scan
from maistro_rsi.quota_burn import QuotaBurnScheduler, discover_models
from maistro_rsi.runner import (
    DEFAULT_WORKSPACE_ROOT,
    RsiCycle,
    RsiCycleConfig,
    RsiCycleResult,
    build_harness,
)
from maistro_rsi.work_source import RsiWorkSource, RsiWorkSourceError, SourcedObjective

logger = structlog.get_logger()

_DEFAULT_ROOT_HYPOTHESIS = (
    "Find one small, measurable improvement to this codebase that keeps the test suite green."
)


def _repo_slug(repo_url: str) -> str:
    """Filesystem-safe identifier for ``repo_url``, used to namespace the
    default tree/ledger filenames so two repos sharing a workspace root never
    collide (and, for the tree, so a mismatch is loud rather than silently
    resuming the wrong repository's nodes).

    The HOST is part of a repository's identity. ``github.com/acme/widget`` and
    ``gitlab.com/acme/widget`` are two different repositories that happen to
    share an owner and a name; slugging on the last two path segments alone
    merged them into one namespace, which is the collision this function exists
    to prevent. The ``git@host:owner/repo`` form is folded to the same slug as
    the ``https://host/owner/repo`` form — same repository, one namespace.
    """
    cleaned = repo_url.removesuffix(".git")
    # scp-like `git@github.com:acme/widget` carries no scheme for urlsplit to
    # find; the negative lookahead keeps `https://…` out of this branch.
    scp = re.match(r"^(?:[^@/]+@)?([^/:]+):(?!//)(.+)$", cleaned)
    if scp:
        host, path = scp.group(1), scp.group(2)
    else:
        parts = urlsplit(cleaned)
        host = parts.hostname or ""
        # No scheme means a bare filesystem path — there is no host to take.
        path = parts.path if parts.scheme else cleaned
    tail = "/".join([segment for segment in path.split("/") if segment][-2:]) or cleaned
    return re.sub(r"[^A-Za-z0-9]+", "-", f"{host}/{tail}" if host else tail).strip("-").lower()


@dataclass
class AutorunConfig:
    """Everything one autonomous experimentation run needs."""

    repo_url: str
    test_command: str
    root_hypothesis: str = _DEFAULT_ROOT_HYPOTHESIS
    # Experiment ideas queued ahead of the LLM proposer; the root hypothesis is
    # itself the first executed experiment, these refine it.
    seed_hypotheses: list[str] = field(default_factory=list)
    # Differential probes: name -> shell command (see RsiCycleConfig).
    benchmark_commands: dict[str, str] = field(default_factory=dict)
    num_cycles: int = 3
    agent_template: str = OPENCODE_TEMPLATE
    # Pluggable code-modification driver: given the experiment prompt, return
    # an ApplyPatchFn. Defaults to the opencode template driver
    # (command_apply_patch); pass e.g.
    # ``lambda prompt: make_builders_apply_patch(prompt)`` (maistro_rsi.local_loop)
    # to drive the native builders agent instead -- both satisfy the same
    # 3-arg ApplyPatchFn the RsiCycle consumes. opencode is one option among
    # several, not the only one.
    apply_patch_factory: Callable[[str], ApplyPatchFn] | None = None
    model: str | None = None
    open_prs: bool = False
    workspace_root: str = DEFAULT_WORKSPACE_ROOT
    base_branch: str = "main"
    # Source pin (#404 AC3) threaded into every cycle's clone: a full
    # 40/64-hex digest. None resolves the remote's HEAD digest first and pins
    # to that — candidate source is always digest-verified.
    source_commit: str | None = None
    # Stop growing the tree once this much wall-clock has elapsed (checked
    # between cycles; a running cycle is never interrupted).
    max_wall_clock_s: float | None = None
    # Explicit model pool; when empty, discovered from LiteLLM at run start.
    available_models: list[str] = field(default_factory=list)
    # -- durable memory (resumable tree + retained learnings) -----------------
    # Tree snapshot: saved atomically after EVERY cycle; loaded (and continued)
    # on the next run unless `fresh` is set. None -> <workspace_root>/htr-tree.json.
    tree_path: str | None = None
    # Start a new tree even if a snapshot exists (the snapshot is overwritten
    # on the first cycle). Learnings are STILL recalled -- fresh discards the
    # tree, never the lessons.
    fresh: bool = False
    # Learnings ledger: append-only JSONL of distilled insights that outlives
    # any single tree. None -> <workspace_root>/learnings.jsonl.
    learnings_path: str | None = None
    # How many prior insights to inject into proposer/prompt context.
    recall_top_k: int = 8
    # -- stall intervention policy (M5-B) --------------------------------------
    # N consecutive non-improving cycles that trigger a lineage review + reseed.
    stall_threshold: int = 3
    # K materially distinct directions requested from the lineage reviewer.
    direction_count: int = 3
    # Park the objective after this many interventions with no subsequent gain.
    park_after: int = 2


def build_prompt(context: HtrContext, prior_learnings: Sequence[str] = ()) -> str:
    """The experiment brief a coding agent receives: the hypothesis to test,
    grounded in the lineage's distilled insights (this tree) and the retained
    learnings recalled from previous runs (any tree), with the ground rules."""
    lines = [
        f"Hypothesis to test: {context.node.hypothesis}",
        "",
        "You are one experiment in an autonomous improvement loop. Make the",
        "smallest focused change that tests this hypothesis. Keep the test",
        "suite green. Do not touch CI config or credentials.",
    ]
    if context.insights:
        lines += ["", "Lessons from earlier experiments on this branch of inquiry:"]
        lines += [f"- {insight}" for insight in context.insights]
    lineage = set(context.insights)
    retained = [lesson for lesson in prior_learnings if lesson not in lineage]
    if retained:
        lines += ["", "Lessons retained from previous runs:"]
        lines += [f"- {lesson}" for lesson in retained]
    return "\n".join(lines)


def template_proposer(context: HtrContext) -> str:
    """Deterministic fallback proposer: refine the seed hypothesis textually."""
    attempt = len(context.tree.nodes)
    return f"Refinement #{attempt} of: {context.node.hypothesis}"


def _lineage_review_prompt(
    context: LineageReviewContext,
) -> tuple[str, list[str], list[str]]:
    """Render the reviewer's prompt from the review context, returning the
    prompt plus the lineage/archive renderings reused for the boundary scan."""
    lineage_lines = [
        f"- [{step.status}] {step.hypothesis} "
        f"(tests_passed={step.tests_passed}, benchmarks "
        f"{step.benchmarks_won}/{step.battles}, improved={step.improved})"
        for step in context.lineage
    ]
    lesson_lines = [f"  lesson: {step.insight}" for step in context.lineage if step.insight]
    archive_lines = [
        f"- SEED={candidate.node_id} (score {candidate.score:.2f}, "
        f"depth {candidate.depth}) {candidate.hypothesis}"
        for candidate in context.archive
    ]
    prompt = (
        f"An autonomous improvement loop stalled after "
        f"{context.stalled_cycles} consecutive non-improving cycles.\n"
        "Failed branch lineage, oldest first, with recorded evidence:\n"
        + "\n".join(lineage_lines)
        + "\n"
        + "\n".join(lesson_lines)
        + "\n\nArchived promising candidates available as reseed branch points:\n"
        + ("\n".join(archive_lines) or "- (none)")
        + "\n\nPropose materially distinct NEXT directions to reseed the loop "
        "with — do not reword anything already tried above. One per line, "
        "optionally prefixed with `SEED=<node_id> ` to branch from a named "
        "archived candidate. Reply with the directions only."
    )
    return prompt, lineage_lines, archive_lines


def make_llm_lineage_reviewer(
    model: str | None = None,
    audit_sink: Callable[[dict[str, object]], object] | None = None,
    correlation: HarvestCorrelation | None = None,
) -> LineageReviewer:
    """An LLM-backed lineage reviewer for the stall-intervention policy.

    Like `make_llm_proposer`, but grounded in the *whole* stalled lineage and
    the archived promising candidates: the review context (every ancestor's
    hypothesis, recorded evidence, and distilled lesson, plus the archive) is
    scanned through the Warden harvest boundary before it is sent, and the
    returned directions are scanned again before they can become node
    hypotheses steering later prompts. Any failure or refusal degrades to the
    deterministic template reviewer — a stalled loop must never be left with
    nothing to reseed from, and must never accept unaudited model output as
    its new directions.
    """
    boundary = WardenHarvestBoundary(Warden(), correlation=correlation, audit_sink=audit_sink)

    async def _review(context: LineageReviewContext) -> Sequence[ReseedDirection]:
        settings = get_settings()
        configure_outbound_policy(settings.litellm.base_url)
        valid_seed_ids = {candidate.node_id for candidate in context.archive}
        prompt, lineage_lines, archive_lines = _lineage_review_prompt(context)
        admission = await boundary.scan(
            {
                "failed_node_id": context.failed_node_id,
                "lineage": lineage_lines,
                "archive": archive_lines,
                "prompt": prompt,
            }
        )
        if not admission.admitted:
            await logger.awarning("rsi_lineage_review_context_refused", outcome=admission.outcome)
            return template_lineage_reviewer(context)
        try:
            body = await _gateway_chat_async(
                base_url=settings.litellm.base_url,
                api_key=settings.litellm.master_key,
                model=model or "default",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=600,
                timeout=60.0,
            )
            text = _extract_chat_content(body)
            directions = parse_review_directions(text, valid_seed_ids)
            if directions:
                # The directions become node hypotheses that steer later
                # prompts — exactly the indirect-injection channel the
                # boundary exists for. Scan them before returning.
                egress = await boundary.scan("\n".join(d.text for d in directions))
                if egress.admitted:
                    return directions
                await logger.awarning(
                    "rsi_lineage_review_directions_refused", outcome=egress.outcome
                )
        except Exception as exc:
            logger.warning("rsi_lineage_reviewer_failed", error=str(exc))
        return template_lineage_reviewer(context)

    return _review


def parse_review_directions(text: str, valid_seed_ids: set[str]) -> list[ReseedDirection]:
    """Parse a reviewer completion into directions — a `SEED=<node_id>` prefix
    is always stripped from the hypothesis text but only *honored* (as the
    reseed branch point) when it names a known archived candidate. Blank or
    bullet-only lines, and a bare `SEED=<id>` with no direction text, carry no
    reseedable idea and are dropped rather than turned into junk hypotheses."""
    directions: list[ReseedDirection] = []
    for line in text.splitlines():
        line = line.strip().lstrip("-•* ")
        if not line:
            continue
        seed_id: str | None = None
        marker = re.match(r"^SEED=([\w-]+)(?:[:\s]+(.+))?$", line)
        if marker:
            line = (marker.group(2) or "").strip()
            if marker.group(1) in valid_seed_ids:
                seed_id = marker.group(1)
        if line:
            directions.append(ReseedDirection(text=line[:500], seed_node_id=seed_id))
    return directions


def _extend_interventions_unique(
    target: list[Intervention], incoming: Sequence[Intervention]
) -> None:
    """Append interventions not already present, comparing by identity.

    The policy owns the authoritative record of its interventions and hands
    the same objects back more than once: each per-cycle partial carries the
    interventions created during that cycle, and ObjectiveParked carries all
    of them. Extending blindly would double-count shared records in the
    result's intervention provenance; extending by identity cannot."""
    known = {id(i) for i in target}
    target.extend(i for i in incoming if id(i) not in known)


async def _recall_prior_learnings(
    ledger: LearningsLedger,
    boundary: WardenHarvestBoundary,
    *,
    top_k: int,
    repo_url: str,
) -> list[str]:
    """Recall prior insights and re-scan each at use time, not just at append
    time: the ledger file sits on disk between runs, and an entry tampered
    with after append (or written by an older version that never scanned)
    would otherwise ride straight into this run's prompts."""
    recalled: list[str] = []
    for insight in ledger.recall(top_k, repo_url=repo_url):
        admission = await boundary.scan(insight)
        if admission.admitted:
            recalled.append(insight)
        else:
            await logger.awarning(
                "rsi_learnings_recall_refused",
                outcome=admission.outcome,
                flags=list(admission.verdict.flags) if admission.verdict else [],
            )
    return recalled


class ProposerCircuitOpen(RuntimeError):
    """The LLM proposer has failed too many consecutive times to keep spending.

    Raised by ``make_llm_proposer`` after ``_MAX_CONSECUTIVE_FALLBACKS``
    gateway failures in a row. Degrading one cycle to the template proposer is
    resilience; degrading every cycle is an infinite spend loop — each
    near-identical template hypothesis still runs a real coding agent and a
    real test suite, and wall clock was the only thing that would stop it.
    ``run_autonomous`` catches this and ends the run cleanly.
    """


_MAX_CONSECUTIVE_FALLBACKS = 3


async def _gateway_chat_async(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, object]],
    max_tokens: int,
    timeout: float,
) -> dict[str, object]:
    """Call the approved gateway Provider seam without registering arbitrary URLs.

    Deliberately does **not** call ``configure_outbound_policy(base_url)``:
    operator-configured origins are registered where settings are read, and
    every other destination stays subject to the guarded transport (#1096).
    """
    provider = LlmGatewayProvider(None, model=model)
    request = ModelChatRequest(
        model=model,
        messages=messages,
        max_tokens=max_tokens,
        protocol="chat_completions",
    )
    endpoint = GatewayEndpoint(
        base_url=base_url,
        api_key=api_key,
        timeout_s=timeout,
    )
    return dict(await execute_model_chat(provider, request, endpoint=endpoint))


def _gateway_chat_sync(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, object]],
    max_tokens: int,
    timeout: float,
) -> dict[str, object]:
    """Synchronous bridge to ``_gateway_chat_async`` for ``HypothesisProposer``."""
    coro = _gateway_chat_async(
        base_url=base_url,
        api_key=api_key,
        model=model,
        messages=messages,
        max_tokens=max_tokens,
        timeout=timeout,
    )
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _extract_chat_content(body: dict[str, object]) -> str:
    """Extract stripped assistant content from a normalized gateway body."""
    choices = body.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else {}
    message = first.get("message") if isinstance(first, dict) else {}
    raw = message.get("content") if isinstance(message, dict) else ""
    return str(raw or "").strip()


def make_llm_proposer(
    model: str | None = None,
    prior_learnings: Sequence[str] = (),
    audit_sink: Callable[[dict[str, object]], object] | None = None,
    correlation: HarvestCorrelation | None = None,
) -> HypothesisProposer:
    """An LLM-backed proposer over the connected LiteLLM instance.

    `HypothesisProposer` is synchronous by contract, so this uses a short
    blocking HTTP call; a failure falls back to `template_proposer` so one
    gateway blip degrades a cycle instead of killing the run — but three
    consecutive failures open the circuit (``ProposerCircuitOpen``) and halt
    the run instead of funding it.
    """
    consecutive_fallbacks = 0
    proposal_boundary = WardenHarvestBoundary(
        Warden(), correlation=correlation, audit_sink=audit_sink
    )

    def _propose(context: HtrContext) -> str:
        nonlocal consecutive_fallbacks
        settings = get_settings()
        # The LiteLLM gateway is operator configuration — a settings field,
        # not a caller argument — so this is where its exact origin is
        # registered (#1096, matching `HomeAssistantIntegration` and the
        # bootstrap builders). `_post` takes arbitrary URLs and must never
        # self-authorize; the guarded transport validates everything else.
        configure_outbound_policy(settings.litellm.base_url)
        lineage = set(context.insights)
        combined = list(context.insights) + [
            lesson for lesson in prior_learnings if lesson not in lineage
        ]
        insights = "\n".join(f"- {i}" for i in combined) or "- (none yet)"
        admission = proposal_boundary.scan_sync(
            {"hypothesis": context.node.hypothesis, "insights": combined}, allow_thread=True
        )
        if not admission.admitted:
            raise ProposerCircuitOpen(
                f"Warden did not admit autonomous proposer context ({admission.outcome})"
            )
        prompt = (
            "You steer an autonomous code-improvement experiment loop.\n"
            f"Current branch of inquiry: {context.node.hypothesis}\n"
            f"Distilled lessons so far (this run and previous runs):\n{insights}\n\n"
            "Propose the single most promising NEXT hypothesis to test — one "
            "sentence, concrete and measurable. Reply with the hypothesis only."
        )
        try:
            body = _gateway_chat_sync(
                base_url=settings.litellm.base_url,
                api_key=settings.litellm.master_key,
                model=model or "default",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=200,
                timeout=60.0,
            )
            text = _extract_chat_content(body)
            if text:
                consecutive_fallbacks = 0
                return text.splitlines()[0][:500]
        except Exception as exc:
            logger.warning("rsi_llm_proposer_failed", error=str(exc))
        consecutive_fallbacks += 1
        if consecutive_fallbacks >= _MAX_CONSECUTIVE_FALLBACKS:
            raise ProposerCircuitOpen(
                f"LLM proposer failed {consecutive_fallbacks} consecutive times; "
                "halting the run rather than burning agent/test cycles on "
                "near-identical template hypotheses."
            )
        return template_proposer(context)

    return _propose


def default_genome(genome_id: str, *, model: str = "default") -> PipelineGenome:
    """A minimal single-node genome so tournament bookkeeping has identities to
    battle under. In the experimentation loop the *evidence* comes from the
    workspace probes, not the genome topology."""
    now = datetime.now(UTC).isoformat()
    return PipelineGenome(
        id=genome_id,
        name=genome_id,
        topology=DAGTopology(
            nodes=[
                NodeGenome(
                    id="worker",
                    role="queen",
                    strategy="react",
                    model=model,
                    temperature=0.2,
                    max_tokens=4096,
                    system_prompt="autorun",
                    max_tool_rounds=5,
                )
            ],
            edges=[],
            entry_node="worker",
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        created_at=now,
        updated_at=now,
    )


class AuditLog:
    """Append-only JSONL trail: one record per attempted experiment.

    Every entry carries an ``outcome`` so a completed cycle and a cycle that
    died before producing a result are distinguishable without inferring it
    from which keys happen to be present.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _append(self, entry: dict[str, object]) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    @staticmethod
    def _identity(context: HtrContext) -> dict[str, object]:
        return {
            "ts": datetime.now(UTC).isoformat(),
            "node_id": context.node.id,
            "depth": context.node.depth,
            "hypothesis": context.node.hypothesis,
        }

    def record_security_event(self, record: dict[str, object]) -> None:
        """Persist a Warden decision in the run's append-only audit trail."""
        event_type = (
            "security.violation" if not record.get("admitted") else "rsi.harvest.warden_admission"
        )
        self._append({"event_type": event_type, **record})

    def record_failure(self, context: HtrContext, error: BaseException) -> None:
        """Record an experiment that never produced an ``RsiCycleResult``.

        A cycle whose coding-agent command fails is pruned as a dead end rather
        than raised, which is right for the tree but left the audit trail with
        no evidence the hypothesis was ever attempted.
        """
        self._append(
            {
                **self._identity(context),
                "outcome": "failed",
                "error_type": type(error).__name__,
                "error": str(error),
            }
        )

    def record_parked(self, exc: ObjectiveParked) -> None:
        """Record a parked objective with its full intervention provenance.

        This is the hand-off artifact to the backlog policy: the objective is
        not retried by this loop, and the trail preserves every intervention's
        lineage review, returned directions, cost, and measured gain so a
        later retry decision is evidence-grounded rather than guessed."""
        self._append(
            {
                "ts": datetime.now(UTC).isoformat(),
                "event_type": "objective.parked",
                "objective": exc.objective,
                "interventions": [i.to_dict() for i in exc.interventions],
            }
        )

    def record(self, context: HtrContext, result: RsiCycleResult) -> None:
        branch = result.branch_result
        entry = {
            **self._identity(context),
            "outcome": "completed",
            "run_id": result.run_id,
            "model": result.model_used,
            "tests_passed": branch.tests_passed,
            "benchmarks_won": result.benchmarks_won,
            "battles": len(result.battles),
            "improved": result.improved,
            "diff_lines": branch.diff.count("\n"),
            "baseline_metrics": branch.baseline_metrics,
            "candidate_metrics": branch.candidate_metrics,
            "quarantine_cleared": branch.quarantine.cleared if branch.quarantine else None,
            "quarantine_flags": list(branch.quarantine.flags) if branch.quarantine else [],
            "pr_url": branch.pr_url,
        }
        self._append(entry)


def _atomic_write_json(path: Path, payload: dict[str, object]) -> None:
    """Write ``payload`` to ``path`` atomically (tmp file + os.replace in the
    same directory), so a crash mid-write can never leave a truncated snapshot
    — the previous complete snapshot survives instead (autorun-7)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


class LearningsLedger:
    """Append-only JSONL of distilled insights that outlives any single tree.

    This is the "retain learnings" half of durable memory: the tree snapshot
    makes a run *resumable*, but the ledger makes the *lessons* permanent — a
    ``--fresh`` run (new tree, new root, even a new disposable sbx sandbox over
    the same mounted workspace) still recalls what previous runs learned.
    """

    def __init__(self, path: str | Path, *, legacy_paths: Sequence[str | Path] = ()) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Read-only fallbacks: ledgers written before the default filename was
        # namespaced by repository. Renaming the default silently orphaned
        # every lesson already on disk, which contradicts the one promise this
        # class makes — that the lessons outlive any single tree. They are
        # recalled from, never appended to: appending would re-merge the
        # namespaces the new name exists to separate. Cross-repo entries in a
        # shared legacy file are still filtered out by `recall`'s repo_url
        # predicate.
        self.legacy_paths = [Path(p) for p in legacy_paths]

    def append(
        self,
        *,
        repo_url: str,
        run_id: str,
        node: HypothesisNode,
        warden_flags: Sequence[str] = (),
        warden_admitted: bool = False,
    ) -> None:
        """Record one executed hypothesis's distilled insight (autorun-10).

        ``warden_flags`` is the scan verdict for the insight text, recorded in
        the entry. The ledger is the one artifact designed to outlive sandbox
        disposal, and ``recall`` feeds it into every future run's prompts —
        a cycle whose output steers a later cycle's prompt is the exact
        indirect-injection shape Warden exists for, so the verdict travels
        with the entry and flagged entries are never recalled.
        """
        if not node.insight:
            return
        flags = list(warden_flags)
        if not warden_admitted and not flags:
            flags = ["warden_not_admitted"]
        entry = {
            "ts": datetime.now(UTC).isoformat(),
            "repo_url": repo_url,
            "run_id": run_id,
            "node_id": node.id,
            "hypothesis": node.hypothesis,
            "insight": node.insight,
            "improved": bool(node.evidence.improved) if node.evidence else False,
            "tests_passed": bool(node.evidence.tests_passed) if node.evidence else False,
            "score": node.score,
            "warden_flags": flags,
            "warden_admitted": warden_admitted,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    def _read_entries(self) -> list[dict[str, object]]:
        """Every entry across the legacy ledgers and this one, oldest file
        first so ``recall``'s recency ordering still holds."""
        entries: list[dict[str, object]] = []
        for path in [*self.legacy_paths, self.path]:
            if path != self.path and path.resolve() == self.path.resolve():
                continue  # legacy name and current name are the same file
            entries.extend(self._read_file(path))
        return entries

    @staticmethod
    def _read_file(path: Path) -> list[dict[str, object]]:
        """Parse one ledger file tolerantly: corrupt or partial lines are
        skipped with a warning (never raise) and a missing/unreadable file is
        an empty ledger (autorun-12)."""
        if not path.exists():
            return []
        try:
            raw_lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            logger.warning("rsi_learnings_read_failed", path=str(path), error=str(exc))
            return []
        entries: list[dict[str, object]] = []
        for line in raw_lines:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                logger.warning("rsi_learnings_corrupt_line_skipped", path=str(path))
                continue
            if isinstance(entry, dict) and entry.get("insight"):
                entries.append(entry)
        return entries

    def recall(self, top_k: int = 8, repo_url: str | None = None) -> list[str]:
        """Prior insights for prompt context, best-first: insights from
        experiments that actually *improved* the agent come before the rest,
        recency breaks ties, duplicates are dropped (autorun-11). Entries whose
        recorded Warden scan flagged the insight are excluded — recall is the
        channel that turns one cycle's output into a later cycle's prompt."""
        entries = self._read_entries()
        entries = [e for e in entries if not e.get("warden_flags")]
        if repo_url is not None:
            entries = [e for e in entries if e.get("repo_url") == repo_url]
        # Most recent first, then stable-sort improved wins to the front.
        entries.reverse()
        entries.sort(key=lambda e: not bool(e.get("improved")))
        seen: set[str] = set()
        insights: list[str] = []
        for entry in entries:
            insight = str(entry["insight"])
            if insight not in seen:
                seen.add(insight)
                insights.append(insight)
            if len(insights) >= top_k:
                break
        return insights


def _default_apply_patch_factory(config: AutorunConfig) -> Callable[[str], ApplyPatchFn]:
    """The opencode-template driver, closing over the configured template."""

    def _make(prompt: str) -> ApplyPatchFn:
        return command_apply_patch(prompt, template=config.agent_template)

    return _make


def build_executor(
    config: AutorunConfig,
    *,
    warden: Warden | None = None,
    audit: AuditLog | None = None,
    prior_learnings: Sequence[str] = (),
    correlation: HarvestCorrelation | None = None,
) -> ExecutorFn:
    """Wire one `RsiCycle` per hypothesis into the coordinator's executor seam.

    Safety defaults are deliberate: quarantine runs with `adversarial_review=None`,
    so a diff touching the agent's own containment surface *parks* (never ships
    as a PR) until a reviewer implementation exists.
    """
    active_warden = warden or Warden()
    harness = build_harness()
    tournament = EloTournament()
    scheduler = QuotaBurnScheduler(InMemoryQuotaTracker())
    cycle_config = RsiCycleConfig(
        repo_url=config.repo_url,
        test_command=config.test_command,
        workspace_root=config.workspace_root,
        open_prs=config.open_prs,
        base_branch=config.base_branch,
        source_commit=config.source_commit,
        benchmark_commands=dict(config.benchmark_commands),
    )

    async def _quarantine_check(diff: str, touched_paths: list[str]) -> QuarantineVerdict:
        return await quarantine_scan(diff, touched_paths, active_warden)

    audit_sink = (
        getattr(audit, "record_security_event", None)
        if getattr(audit, "path", None) is not None
        else None
    )
    prompt_boundary = WardenHarvestBoundary(
        active_warden,
        # Correlation is supplied by the run that owns this executor (its
        # campaign identity); standalone callers keep the repository identity
        # available at this seam.
        correlation=correlation or HarvestCorrelation(source_repository=config.repo_url),
        audit_sink=audit_sink,
    )

    async def _execute(context: HtrContext) -> ExecutionReport:
        prompt = build_prompt(context, prior_learnings)
        admission = await prompt_boundary.scan(
            {"hypothesis": context.node.hypothesis, "insights": context.insights, "prompt": prompt}
        )
        if not admission.admitted:
            return ExecutionReport(
                evidence=HypothesisEvidence(
                    tests_passed=False, benchmarks_won=0, battles=0, improved=False
                ),
                insight="RSI objective was not admitted by Warden",
            )
        cycle = RsiCycle(
            cycle_config,
            harness,
            tournament,
            scheduler,
            (config.apply_patch_factory or _default_apply_patch_factory(config))(prompt),
            quarantine_check=_quarantine_check,
        )
        if config.available_models:
            models = list(config.available_models)
        else:
            try:
                models = await discover_models()
            except Exception as exc:
                # Suppress the failure ONLY for a run whose scoring never needs
                # a model. Two such runs exist: one with `benchmark_commands`,
                # where RsiCycle._score compares the differential workspace
                # metrics captured around the patch and never builds an
                # llm_call; and one with an explicit `config.model`, which
                # gives the scheduler a real pool without discovery.
                #
                # Every other run falls through to the stock genome benchmark
                # suite with `llm_call=None`, which scores heuristically. Those
                # heuristic scores still populate the tournament, so the tree
                # keeps ranking hypotheses and reporting winners while the
                # ranking carries no signal — experiment selection quietly
                # becomes noise. An empty pool is a real failure there, so it
                # is raised rather than logged.
                if not config.benchmark_commands and not config.model:
                    raise
                logger.warning(
                    "rsi_model_discovery_failed",
                    error=str(exc),
                    probe_scored=bool(config.benchmark_commands),
                    configured_model=config.model,
                )
                models = [config.model] if config.model else []
        try:
            result = await cycle.run(
                default_genome("baseline", model=config.model or "default"),
                default_genome(f"candidate-{context.node.id}", model=config.model or "default"),
                models,
            )
        except ApplyPatchError as exc:
            # A failing coding-agent command is a normal outcome the tree is
            # designed to prune as a dead end, not a fatal error that should
            # abort the whole autorun and strand every later hypothesis.
            logger.warning("rsi_apply_patch_failed", node_id=context.node.id, error=str(exc))
            # Audit the failure before returning. This early return used to skip
            # `audit.record` entirely, so the append-only trail held only the
            # cycles that completed — the one class of cycle an operator most
            # needs to reconstruct (why did this hypothesis die?) was the class
            # that left no record at all.
            if audit is not None:
                audit.record_failure(context, exc)
            return ExecutionReport(
                evidence=HypothesisEvidence(
                    tests_passed=False, benchmarks_won=0, battles=0, improved=False
                ),
                insight=f"agent command failed: {exc}",
            )
        if audit is not None:
            audit.record(context, result)
        return report_from_cycle_result(result)

    return _execute


def _tree_envelope(raw: Any) -> Any:
    """Normalize a persisted snapshot into the envelope shape.

    Snapshots written before the envelope existed are the bare tree dict
    (``{"root_id", "nodes"}``). The ``repo_url`` check in the caller already
    tolerates a missing ``repo_url`` — i.e. it already declares those snapshots
    readable — so raising ``KeyError`` on the missing "tree" key was an
    inconsistency rather than a policy, and it made every pre-envelope resume
    crash instead of continuing. Accept the legacy shape; the root-hypothesis
    check still catches a mismatched tree, which is the only check available
    for a snapshot that never recorded its repo.
    """
    if isinstance(raw, dict) and "nodes" in raw and "tree" not in raw:
        return {"repo_url": None, "tree": raw}
    return raw


def _load_or_create_tree(
    config: AutorunConfig, tree_path: Path
) -> tuple[HypothesisTree, dict[str, Any] | None]:
    """Resume the persisted tree when one exists (and ``fresh`` is unset), else
    start a new one. Seeds are expanded only on a NEW tree — on resume they are
    already nodes and re-expanding would duplicate them (autorun-8).

    Returns the tree plus the persisted intervention-policy state (``None`` for
    a new tree): the stall streak, intervention records, and next intervention
    index ride in the snapshot envelope beside the tree so a resumed campaign
    keeps its ``park_after`` accounting and never reissues an
    ``intervention_id`` (autorun-15). Missing ``policy`` — snapshots written
    before the field existed — restores as None, i.e. the pre-policy resume
    behavior.

    The snapshot is a small envelope (``{"repo_url", "tree", "policy"}``), not
    the bare tree dict: a persisted tree whose ``repo_url`` OR root hypothesis differs
    from the configured one is refused with a clear error. Namespacing the
    default path by repo (see ``run_autonomous``) already keeps different
    repos from colliding; this envelope check is defense-in-depth for the
    case where two repos happen to share both the default hypothesis and an
    explicit ``--tree-path`` override — silently continuing (or discarding) a
    different investigation is always wrong; ``fresh=True`` is the explicit
    way to start over.
    """
    if config.fresh or not tree_path.exists():
        tree = HypothesisTree(config.root_hypothesis)
        for hypothesis in config.seed_hypotheses:
            tree.expand(tree.root_id, hypothesis)
        return tree, None

    raw = json.loads(tree_path.read_text(encoding="utf-8"))
    envelope = _tree_envelope(raw)
    restored_repo = envelope.get("repo_url")
    if restored_repo is not None and restored_repo != config.repo_url:
        raise ValueError(
            f"persisted tree at {tree_path} belongs to repo {restored_repo!r}, "
            f"which differs from the configured {config.repo_url!r}; "
            "pass --fresh to start a new tree (retained learnings still apply)"
        )
    tree = HypothesisTree.from_dict(envelope["tree"])
    restored_root = tree.nodes[tree.root_id].hypothesis
    if restored_root != config.root_hypothesis:
        raise ValueError(
            f"persisted tree at {tree_path} has root hypothesis {restored_root!r}, "
            f"which differs from the configured {config.root_hypothesis!r}; "
            "pass --fresh to start a new tree (retained learnings still apply)"
        )
    logger.info(
        "rsi_autorun_tree_resumed",
        tree_path=str(tree_path),
        **tree.summary(),
    )
    raw_policy = envelope.get("policy")
    policy_state = raw_policy if isinstance(raw_policy, dict) else None
    return tree, policy_state


async def _claim_seed_objective(
    work_source: RsiWorkSource,
    provenance: RsiCycleProvenance,
    tree: HypothesisTree,
    *,
    actor: str,
) -> SourcedObjective | None:
    """Claim the campaign's seed objective from the generic work source.

    The claim and its #101 receipt go through the authorized surface; the
    claimed item's instruction is always bound into the tree as a queued
    hypothesis (the coordinator drains queued hypotheses first). A tree that
    already carries a node with the same instruction — a crash-resume of this
    very item — is reused rather than duplicated (the same dedupe rule as the
    config seeds), so a *newly* claimed item is never settled on a resumed
    tree's unrelated evidence (see :func:`_settle_sourced_objective`).
    """
    sourced = await work_source.next_objective(actor=actor, workspace_id=provenance.workspace_id)
    if sourced is None:
        return None
    await work_source.record_claim(sourced, actor_principal_id=actor)
    _bind_objective_node(tree, sourced.instruction)
    return sourced


def _bind_objective_node(tree: HypothesisTree, instruction: str) -> HypothesisNode:
    """Bind a claimed work item to the tree and return its node.

    The binding is structural: the item's instruction becomes (or already is)
    a node, so closure can later be restricted to executed work inside that
    node's lineage instead of the tree's cumulative best.
    """
    existing = next((n for n in tree.nodes.values() if n.hypothesis == instruction), None)
    if existing is not None:
        return existing
    return tree.expand(tree.root_id, instruction)


def _in_claimed_lineage(
    tree: HypothesisTree, node_id: str | None, claimed_node_id: str | None
) -> bool:
    """Whether a node's lineage runs through the claimed item's node.

    A node descending from the claimed item's node is attributable to that
    item's executed work: only an executed (non-abandoned) node can have been
    expanded further, so a descendant best candidate implies the item itself
    was worked.
    """
    if node_id is None or claimed_node_id is None:
        return False
    current: str | None = node_id
    while current is not None:
        if current == claimed_node_id:
            return True
        current = tree.nodes[current].parent_id
    return False


async def _maybe_claim_seed(
    work_source: RsiWorkSource | None,
    provenance: RsiCycleProvenance | None,
    tree: HypothesisTree,
    *,
    actor: str,
) -> SourcedObjective | None:
    """Claim a seed objective when both adapters are wired, else None."""
    if work_source is None or provenance is None:
        return None
    return await _claim_seed_objective(work_source, provenance, tree, actor=actor)


def _require_canonical_pair(
    work_source: RsiWorkSource | None, provenance: RsiCycleProvenance | None
) -> None:
    """Refuse the half-state before anything is claimed or run (#50).

    A claimed backlog item must be worked under canonical Run identity, never
    an RSI-private one.
    """
    if work_source is not None and provenance is None:
        raise ValueError(
            "work_source requires provenance: a claimed backlog item must be worked "
            "under canonical Run identity, not an RSI-private one"
        )


def _context_node_id(context: Any) -> str | None:
    """The hypothesis node id one executor-call context carries, if any."""
    node = getattr(context, "node", None)
    node_id = getattr(node, "id", None)
    return str(node_id) if node_id else None


def _claimed_lineage_binder(
    tree: HypothesisTree, sourced: SourcedObjective | None
) -> Callable[[Any], bool] | None:
    """The predicate scoping the claimed identity to its lineage, or None.

    ``None`` when nothing was claimed (nothing to scope) or the claimed
    instruction is not in the tree (nothing to attribute through): the wrap
    then behaves as before this predicate existed. With a claim, the binder
    accepts only the cycles executing inside the claimed item's lineage —
    the same attribution rule settlement applies when it refuses to close
    on another branch's evidence.
    """
    if sourced is None:
        return None
    claimed_node = next(
        (n for n in tree.nodes.values() if n.hypothesis == sourced.instruction), None
    )
    if claimed_node is None:
        return None
    return lambda context: _in_claimed_lineage(tree, _context_node_id(context), claimed_node.id)


def _wrap_canonical_executor(
    active_executor: ExecutorFn,
    provenance: RsiCycleProvenance | None,
    work_source: RsiWorkSource | None,
    *,
    work_actor: str,
    config: AutorunConfig,
    run_id: str,
    cycle_records: list[CanonicalCycleRecord],
    sourced: SourcedObjective | None = None,
    bind_if: Callable[[Any], bool] | None = None,
) -> ExecutorFn:
    """Wrap the campaign executor so each cycle is one canonical Run (#50).

    A claimed backlog item must be worked under canonical Run identity, never
    an RSI-private one — the half-state is refused by the caller before any
    claim is taken, rather than discovered mid-campaign. When the campaign
    claimed a work item (``sourced``), the item's id and its canonical Goal
    binding are copied by reference onto the Runs the campaign admits for the
    claimed item's own executed lineage — ``bind_if`` (the claimed-lineage
    predicate the caller derives from the tree) keeps the tree's other work
    (root hypothesis, seeds, stall-review reseeds) from being filed as
    durable evidence attributed to work the item never produced (#50, #458).
    """
    if work_source is not None and provenance is None:
        raise ValueError(
            "work_source requires provenance: a claimed backlog item must be worked "
            "under canonical Run identity, not an RSI-private one"
        )
    if provenance is None:
        return active_executor
    work_item_id = sourced.item_id if sourced is not None else None
    goal_id = sourced.goal_id if sourced is not None else None
    goal_revision = sourced.goal_revision if sourced is not None else None
    return provenance.wrap_executor(
        active_executor,
        campaign_id=run_id,
        actor_principal_id=work_actor,
        budget={
            "max_wall_clock_s": config.max_wall_clock_s,
            "max_cycles": config.num_cycles,
        },
        records=cycle_records,
        work_item_id=work_item_id,
        goal_id=goal_id,
        goal_revision=goal_revision,
        bind_if=bind_if,
    )


def _citing_cycle(
    result: CoordinatorResult, cycle_records: Sequence[CanonicalCycleRecord]
) -> CanonicalCycleRecord | None:
    """The canonical Run to cite for a campaign's settlement receipts.

    Prefers the Run behind the campaign's best candidate; falls back to the
    first executed cycle's Run so an unimproved campaign still cites real
    evidence rather than none.
    """
    best = result.best
    if best is not None:
        cite = next((r for r in cycle_records if r.cycle_id == best.id), None)
        if cite is not None:
            return cite
    return cycle_records[0] if cycle_records else None


def _proven_improved(result: CoordinatorResult) -> bool:
    """Whether the campaign's best candidate is a proven improvement."""
    best = result.best
    return best is not None and best.evidence is not None and best.evidence.improved


async def _propose_discovered_work(
    work_source: RsiWorkSource,
    sourced: SourcedObjective,
    result: CoordinatorResult,
    *,
    cite: CanonicalCycleRecord | None,
    actor: str,
) -> None:
    """File stall-review directions as new PROPOSED backlog work (#50).

    A stall intervention's reviewer directions are discovered prerequisites:
    the campaign found the current item needs new directions. They are filed
    as new items in the generic backlog — proposed work with visible RSI
    provenance, never a silent widening of the claimed item's scope — and
    journaled against the Run that discovered them.

    They are filed *standalone*, not as children of the claimed item: the
    backlog forbids both decomposing a terminal parent and closing a parent
    with open children, so any parent link to the claimed item would either
    crash settlement after closure (the uncaught ``BacklogClosureError``)
    or block closure outright. The claimed item is named in each child's
    details, and :meth:`record_discovered_work` journals the children
    against the item with the discovering Run's identity — the provenance
    link lives in the audit trail, not in parentage.
    """
    child_ids: list[str] = []
    for intervention in result.interventions:
        for direction in intervention.directions:
            try:
                child_id = await work_source.propose_discovered_work(
                    actor=actor,
                    workspace_id=sourced.workspace_id,
                    title=direction.text,
                    details=(
                        f"Discovered by RSI stall review (intervention {intervention.index}) "
                        f"under {sourced.item_id}; proposed as new work, not a widening "
                        f"of {sourced.item_id}."
                    ),
                )
            except RsiWorkSourceError as exc:
                logger.warning("rsi_discovered_work_unfiled", error=str(exc))
                continue
            child_ids.append(child_id)
    if child_ids:
        await work_source.record_discovered_work(
            sourced,
            child_item_ids=child_ids,
            discovered_by_run_id=cite.run_id if cite is not None else None,
            summary="stall review directions filed as discovered work",
        )


def _release_reason(improved: bool, attributable: bool, cite: CanonicalCycleRecord | None) -> str:
    """Why the claim is being released instead of the item being closed.

    Ordered so the reason names the FIRST failed requirement: evidence,
    attribution, then citability. The close branch above requires all three.
    """
    if not improved:
        return "no proven improvement"
    if not attributable:
        return "improvement not attributable to this item's executed work"
    return "no canonical run to cite"


async def _settle_sourced_objective(
    work_source: RsiWorkSource,
    sourced: SourcedObjective,
    result: CoordinatorResult,
    cycle_records: Sequence[CanonicalCycleRecord],
    *,
    actor: str,
) -> None:
    """File the claimed item's evidence/closure receipts after a campaign.

    Every receipt cites canonical Run identity (#101). Closure happens only
    on a proven improvement *attributable to the claimed item* — the best
    candidate must descend from the node bound to the item's instruction —
    with the citing Run as one evidence ref beside the campaign's own
    account; a completed Run alone is never closure evidence
    (ADR-082426-19ed), and neither is a resumed tree's cumulative best from
    a predecessor item. Anything less releases the claim: the item stays
    open for the next claimant instead of being quietly closed on evidence
    it never produced. Discovered work from any stall review is proposed
    back into the generic backlog either way.
    """
    cite = _citing_cycle(result, cycle_records)
    claimed_node = next(
        (n for n in result.tree.nodes.values() if n.hypothesis == sourced.instruction), None
    )
    attributable = _in_claimed_lineage(
        result.tree,
        result.best.id if result.best else None,
        claimed_node.id if claimed_node else None,
    )
    if cite is not None:
        await work_source.record_cycle_evidence(
            sourced,
            run_id=cite.run_id,
            node_run_id=cite.node_run_id,
            attempt_id=cite.attempt_id,
            summary=f"RSI campaign finished: {len(result.steps)} cycle(s) executed",
        )
    improved = _proven_improved(result)
    if improved and attributable and cite is not None:
        await work_source.close(
            sourced,
            actor=actor,
            evidence_refs=(
                f"run:{cite.run_id}",
                f"autorun-cycles:{len(result.steps)}",
            ),
            run_id=cite.run_id,
            node_run_id=cite.node_run_id,
            attempt_id=cite.attempt_id,
            closure_summary="RSI campaign produced an improved candidate for this item",
        )
    else:
        await work_source.release(
            sourced,
            actor=actor,
            reason=_release_reason(improved, attributable, cite),
        )
    await _propose_discovered_work(work_source, sourced, result, cite=cite, actor=actor)


async def _settle_if_sourced(
    work_source: RsiWorkSource | None,
    sourced: SourcedObjective | None,
    result: CoordinatorResult,
    cycle_records: Sequence[CanonicalCycleRecord],
    *,
    actor: str,
) -> None:
    """Settle the claimed item after a campaign, when one was claimed."""
    if work_source is None or sourced is None:
        return
    await _settle_sourced_objective(work_source, sourced, result, cycle_records, actor=actor)


async def _record_objective_parked(audit: AuditLog, exc: ObjectiveParked) -> None:
    """Log the park and append its provenance record to the audit trail."""
    await logger.awarning(
        "rsi_objective_parked",
        objective=exc.objective,
        interventions=len(exc.interventions),
    )
    audit.record_parked(exc)


async def _checkpoint_steps(
    completed: Sequence[str],
    *,
    tree: HypothesisTree,
    tree_path: Path,
    repo_url: str,
    run_id: str,
    ledger: LearningsLedger,
    ledger_boundary: WardenHarvestBoundary,
    policy: InterventionPolicy,
) -> None:
    """Ledger the executed steps' insights, then checkpoint the tree snapshot.

    Ledger first, then tree: if the process dies between these two writes, at
    worst a node's insight is appended twice on a later resume (recall()
    dedupes by insight text) rather than lost forever — the tree still marks
    the node EXPLORED either way, so losing the insight instead of the write
    ordering is the one true crash window to close (autorun-10/11's
    retained-learnings guarantee depends on every executed insight reaching
    the ledger).
    """
    for node_id in completed:
        node = tree.nodes[node_id]
        flags: tuple[str, ...] = ()
        admitted = False
        if node.insight:
            admission = await ledger_boundary.scan(node.insight)
            flags = admission.verdict.flags if admission.verdict else ()
            admitted = admission.admitted
        ledger.append(
            repo_url=repo_url,
            run_id=run_id,
            node=node,
            warden_flags=flags,
            warden_admitted=admitted,
        )
    _atomic_write_json(
        tree_path,
        {
            "repo_url": repo_url,
            "tree": tree.to_dict(),
            # The intervention policy's mutable state rides beside the tree so
            # a resumed run keeps its streak, ``park_after`` accounting, and
            # intervention_id sequence (autorun-15).
            "policy": policy.state_dict(),
        },
    )


async def run_autonomous(
    config: AutorunConfig,
    *,
    executor: ExecutorFn | None = None,
    proposer: HypothesisProposer | None = None,
    audit: AuditLog | None = None,
    ledger: LearningsLedger | None = None,
    provenance: RsiCycleProvenance | None = None,
    work_source: RsiWorkSource | None = None,
    work_actor: str = "rsi-campaign",
) -> CoordinatorResult:
    """Run the full autonomous experimentation loop and return the grown tree.

    Durable memory (autorun-7..12): the tree snapshot is written atomically
    after every cycle so the run is resumable, and each cycle's distilled
    insight is appended to the LearningsLedger so the *lessons* survive even a
    ``fresh`` tree. Prior learnings are recalled into the proposer and the
    experiment prompts on every start, resumed or fresh.

    `executor`/`proposer`/`audit`/`ledger` are injectable for tests; production
    wiring is the default. The wall-clock budget is enforced between cycles.

    Canonical convergence (#50): with ``provenance``, every cycle executes as
    one canonical Run/NodeRun/Attempt in the authorized Workspace/Project —
    the campaign keeps its own hypothesis-tree logic and gains canonical
    execution identity, never a second one. With ``work_source`` (requires
    ``provenance``), the campaign's seed objective is claimed from the generic
    Workspace backlog through the authorized surface (#98/#100), and the
    claimed item's evidence/closure receipts cite the canonical Runs (#101)
    — RSI consumes the generic work-source contracts instead of owning one.
    """
    run_id = uuid.uuid4().hex[:10]
    # Every Warden admission decision this run records is attributable to it:
    # the campaign id ties proposer/executor/ledger verdicts to one run, the
    # repository identity to one source tree (credentials stripped by the
    # boundary's audit redaction).
    run_correlation = HarvestCorrelation(
        campaign_id=run_id,
        source_repository=config.repo_url,
    )
    repo_slug = _repo_slug(config.repo_url)
    tree_path = Path(config.tree_path or Path(config.workspace_root) / f"htr-tree-{repo_slug}.json")
    active_ledger = ledger or LearningsLedger(
        config.learnings_path or Path(config.workspace_root) / f"learnings-{repo_slug}.jsonl",
        # Only when the default path is in use. An explicit `learnings_path`
        # is the operator naming the file they want read; quietly folding in
        # another one would be the surprise, not the service.
        legacy_paths=(
            () if config.learnings_path else (Path(config.workspace_root) / "learnings.jsonl",)
        ),
    )
    # Scan recalled insights AGAIN at use time, not just at append time: the
    # ledger file sits on disk between runs, and an entry tampered with after
    # append (or written by an older version that never scanned) would
    # otherwise ride straight into this run's prompts (_recall_prior_learnings).
    active_audit = audit or AuditLog(Path(config.workspace_root) / f"autorun-{run_id}.jsonl")
    audit_sink = (
        getattr(active_audit, "record_security_event", None)
        if getattr(active_audit, "path", None) is not None
        else None
    )
    ledger_boundary = WardenHarvestBoundary(
        Warden(), correlation=run_correlation, audit_sink=audit_sink
    )
    prior_learnings = await _recall_prior_learnings(
        active_ledger,
        ledger_boundary,
        top_k=config.recall_top_k,
        repo_url=config.repo_url,
    )

    active_executor = executor or build_executor(
        config,
        audit=active_audit,
        prior_learnings=prior_learnings,
        correlation=run_correlation,
    )
    # Canonical convergence (#50): one Run/NodeRun/Attempt per executed cycle.
    # The half-state (work source without canonical provenance) is refused
    # here, before any claim is taken or any cycle runs.
    _require_canonical_pair(work_source, provenance)
    cycle_records: list[CanonicalCycleRecord] = []
    active_proposer = proposer or make_llm_proposer(
        config.model,
        prior_learnings=prior_learnings,
        audit_sink=audit_sink,
        correlation=run_correlation,
    )

    tree, policy_state = _load_or_create_tree(config, tree_path)

    # Generic work-source consumption (#50/#98/#100): the campaign's first
    # objective is *claimed* from the authorized Workspace backlog rather
    # than invented — the coordinator still drains queued hypotheses first,
    # so the claimed item is worked before anything else is proposed. The
    # instruction is always bound into the tree (a resumed tree reuses the
    # node if this item is a crash-resume, otherwise it gains a new queued
    # node), so settlement can restrict closure to the item's own lineage
    # instead of the tree's cumulative best.
    sourced = await _maybe_claim_seed(work_source, provenance, tree, actor=work_actor)

    # The claimed work item's identity and Goal binding ride on the Runs the
    # campaign admits for the claimed item's own executed lineage (#50): wrap
    # only after the claim, so the wrap can copy them by reference from the
    # claim onto the canonical provenance — scoped to that lineage, because a
    # campaign also executes nodes the item never produced (the root
    # hypothesis, configured seeds, stall-review reseeds) and stamping the
    # claimed identity onto those Runs would file misattributed durable
    # evidence, the exact misattribution settlement refuses to close on.
    lineage_bind = _claimed_lineage_binder(tree, sourced)
    active_executor = _wrap_canonical_executor(
        active_executor,
        provenance,
        work_source,
        work_actor=work_actor,
        config=config,
        run_id=run_id,
        cycle_records=cycle_records,
        sourced=sourced,
        bind_if=lineage_bind,
    )

    # M5-B stall policy: N non-improving cycles trigger a lineage review over
    # the stalled branch's full evidence + the archived promising candidates,
    # reseeding the frontier from the returned distinct directions; repeated
    # gainless interventions park the objective (ObjectiveParked) so the
    # backlog policy — not this loop — decides on a retry.
    intervention_policy = InterventionPolicy(
        config=InterventionConfig(
            stall_threshold=config.stall_threshold,
            direction_count=config.direction_count,
            park_after=config.park_after,
        ),
        reviewer=make_llm_lineage_reviewer(
            config.model,
            audit_sink=audit_sink,
            correlation=run_correlation,
        ),
    )
    if policy_state is not None:
        # Configuration comes from this run; only the accumulated state (streak,
        # intervention records, next index) crosses the resume boundary.
        intervention_policy.restore_state(policy_state)
        await logger.ainfo(
            "rsi_autorun_policy_state_restored",
            interventions=len(intervention_policy.interventions),
            next_index=intervention_policy.next_index,
            consecutive_non_improving=(intervention_policy.tracker.consecutive_non_improving),
        )

    coordinator = HtrCoordinator(tree, active_executor, policy=intervention_policy)
    started = time.monotonic()
    steps: list[str] = []
    interventions: list[Intervention] = []

    for _ in range(config.num_cycles):
        budget = config.max_wall_clock_s
        if budget is not None and time.monotonic() - started >= budget:
            await logger.awarning("rsi_autorun_budget_exhausted", steps=len(steps))
            break
        try:
            partial = await coordinator.run(1, active_proposer)
        except ProposerCircuitOpen as exc:
            # Three consecutive gateway failures: halt rather than fund an
            # endless run of near-identical template hypotheses.
            await logger.awarning("rsi_autorun_proposer_circuit_open", error=str(exc))
            break
        except FrontierExhausted:
            # select_seed() raises once the root is abandoned and nothing
            # remains EXPLORED — an ordinary exhausted frontier, not a fatal
            # error. Return the partial result instead of crashing the loop,
            # exactly like the wall-clock budget path above.
            #
            # Caught by TYPE, not by matching "abandoned" against a ValueError
            # message. The proposer and the executor are both injectable and
            # both run inside this call; a ValueError raised by either one
            # whose message merely mentioned an abandoned anything was landing
            # here and being logged as a clean stop.
            await logger.awarning("rsi_autorun_frontier_exhausted", steps=len(steps))
            break
        except ObjectiveParked as exc:
            # park_after interventions produced no gain: stop spending on this
            # objective and hand it back to the backlog policy with full
            # intervention provenance — the append-only audit trail carries the
            # parked record (objective, every intervention's lineage review,
            # directions, cost, and measured gain), so a later operator or
            # backlog policy can decide whether and when to retry.
            # The policy's records include interventions already collected
            # from earlier per-cycle partial results — extend by identity, not
            # blindly, or a park double-counts them.
            _extend_interventions_unique(interventions, exc.interventions)
            # The park fires after the triggering cycle already executed and
            # recorded its node in the shared tree; the coordinator's partial
            # result never returns, so recover those steps from the exception
            # and checkpoint them — otherwise the result omits an executed
            # experiment and the snapshot leaves the node OPEN for a later
            # resume to execute again.
            steps.extend(exc.steps)
            await _checkpoint_steps(
                exc.steps,
                tree=tree,
                tree_path=tree_path,
                repo_url=config.repo_url,
                run_id=run_id,
                ledger=active_ledger,
                ledger_boundary=ledger_boundary,
                policy=intervention_policy,
            )
            await _record_objective_parked(active_audit, exc)
            break
        steps.extend(partial.steps)
        _extend_interventions_unique(interventions, partial.interventions)
        await _checkpoint_steps(
            partial.steps,
            tree=tree,
            tree_path=tree_path,
            repo_url=config.repo_url,
            run_id=run_id,
            ledger=active_ledger,
            ledger_boundary=ledger_boundary,
            policy=intervention_policy,
        )

    result = CoordinatorResult(tree=tree, steps=steps, interventions=interventions)
    await _settle_if_sourced(work_source, sourced, result, cycle_records, actor=work_actor)
    best = result.best
    await logger.ainfo(
        "rsi_autorun_complete",
        run_id=run_id,
        steps=len(steps),
        best_node=best.id if best else None,
        best_score=best.score if best else None,
        audit=str(active_audit.path),
        tree=str(tree_path),
        learnings=str(active_ledger.path),
        prior_learnings_recalled=len(prior_learnings),
    )
    return result


def _parse_benchmarks(pairs: list[str]) -> dict[str, str]:
    """Parse repeated ``name=command`` options into the benchmark map."""
    commands: dict[str, str] = {}
    for pair in pairs:
        name, sep, command = pair.partition("=")
        if not sep or not name.strip() or not command.strip():
            raise argparse.ArgumentTypeError(f"expected NAME=COMMAND, got: {pair!r}")
        commands[name.strip()] = command.strip()
    return commands


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="maistro-rsi-autorun",
        description="Autonomous exploratory RSI: hypothesis loop over a repo.",
    )
    parser.add_argument("--repo", required=True, help="git URL of the repo to experiment on")
    parser.add_argument("--test-command", required=True, help="test suite command")
    parser.add_argument("--cycles", type=int, default=3, help="number of experiments to run")
    parser.add_argument("--hypothesis", default=_DEFAULT_ROOT_HYPOTHESIS, help="root hypothesis")
    parser.add_argument(
        "--seed", action="append", default=[], help="extra seed hypothesis (repeatable)"
    )
    parser.add_argument(
        "--benchmark",
        action="append",
        default=[],
        metavar="NAME=COMMAND",
        help="differential workspace probe (repeatable)",
    )
    parser.add_argument("--agent-template", default=OPENCODE_TEMPLATE)
    parser.add_argument("--model", default=None, help="model for proposer/genomes")
    parser.add_argument("--open-prs", action="store_true")
    parser.add_argument("--workspace-root", default=DEFAULT_WORKSPACE_ROOT)
    parser.add_argument("--base-branch", default="main")
    parser.add_argument("--max-seconds", type=float, default=None, help="wall-clock budget")
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="start a new tree even if a snapshot exists (retained learnings still apply)",
    )
    parser.add_argument(
        "--tree-path", default=None, help="tree snapshot path (default: <workspace>/htr-tree.json)"
    )
    parser.add_argument(
        "--learnings-path",
        default=None,
        help="learnings ledger path (default: <workspace>/learnings.jsonl)",
    )
    parser.add_argument(
        "--stall-threshold",
        type=int,
        default=3,
        help="N consecutive non-improving cycles that trigger a lineage review + reseed",
    )
    parser.add_argument(
        "--direction-count",
        type=int,
        default=3,
        help="K materially distinct directions requested from the lineage reviewer",
    )
    parser.add_argument(
        "--park-after",
        type=int,
        default=2,
        help="park the objective after this many interventions with no subsequent gain",
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help=(
            "canonical wiring (#50): the Workspace the campaign files its Runs in and "
            "whose authorized backlog it draws work from; without it the campaign runs "
            "without a work source and under RSI-local cycle identity only"
        ),
    )
    parser.add_argument(
        "--actor",
        default="rsi-autorun",
        help="principal the campaign is attributed to and whose membership authorizes it",
    )
    parser.add_argument(
        "--state-db",
        default=None,
        help="durable SQLite state db for the canonical stores (in-memory without it)",
    )
    parser.add_argument(
        "--backlog-md",
        default=None,
        help="interim root BACKLOG.md imported through the #102 cutover seam before the first claim",
    )
    return parser


async def _run_autonomous_wired(args: argparse.Namespace, config: AutorunConfig) -> int:
    """Run the campaign with the canonical wiring when the operator scopes one.

    ``--workspace`` is the opt-in: the adapters are built by
    :func:`wire_canonical_rsi` — the same factory every RSI consumer shares —
    and the campaign's cycles become canonical Runs against the generic work
    source. Without it the loop keeps its historical behavior: no claim is
    taken (a work source needs a scope to authorize against) and cycles run
    under the coordinator's own bookkeeping.
    """
    adapters = None
    run_kwargs: dict[str, Any] = {}
    try:
        if args.workspace:
            adapters = await wire_canonical_rsi(
                workspace_id=args.workspace,
                actor=args.actor,
                state_db=args.state_db,
                backlog_md=args.backlog_md,
            )
            run_kwargs["provenance"] = adapters.provenance
            run_kwargs["work_source"] = adapters.work_source
            run_kwargs["work_actor"] = args.actor
        result = await run_autonomous(config, **run_kwargs)
    finally:
        if adapters is not None:
            await adapters.aclose()
    best = result.best
    print(f"steps: {len(result.steps)}")
    if best is not None:
        print(f"best: [{best.score}] {best.hypothesis}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    config = AutorunConfig(
        repo_url=args.repo,
        test_command=args.test_command,
        root_hypothesis=args.hypothesis,
        seed_hypotheses=list(args.seed),
        benchmark_commands=_parse_benchmarks(args.benchmark),
        num_cycles=args.cycles,
        agent_template=args.agent_template,
        model=args.model,
        open_prs=args.open_prs,
        workspace_root=args.workspace_root,
        base_branch=args.base_branch,
        max_wall_clock_s=args.max_seconds,
        fresh=args.fresh,
        tree_path=args.tree_path,
        learnings_path=args.learnings_path,
        stall_threshold=args.stall_threshold,
        direction_count=args.direction_count,
        park_after=args.park_after,
    )
    return asyncio.run(_run_autonomous_wired(args, config))


__all__ = [
    "AuditLog",
    "AutorunConfig",
    "LearningsLedger",
    "build_executor",
    "build_prompt",
    "default_genome",
    "main",
    "make_llm_lineage_reviewer",
    "make_llm_proposer",
    "run_autonomous",
    "template_proposer",
]
