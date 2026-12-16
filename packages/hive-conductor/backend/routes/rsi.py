"""RSI API routes -- start/stop self-improvement runs, inspect cycles,
review patches (approve/deny → trains Ralph), auto-PR approved changes.

Cleanup mode (entry A) drives ``LocalRsiLoop`` against a repo + test command.
Greenfield mode (entry B, benchmark tournament) is scaffolded.
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
from services import rsi_activation, rsi_execution_policy

router = APIRouter(tags=["rsi"])
logger = logging.getLogger(__name__)


class StartRunBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mode: str = "cleanup"
    repo_path: str
    #: The NAME of a server-held test profile, not a command (#305). A profile
    #: resolves to an argument vector, so nothing the caller sends is ever
    #: interpreted by a shell.
    test_profile: str = "pytest"
    #: Accepted only so the route can refuse it out loud. `extra="ignore"`
    #: would drop an old client's command silently and run a different one,
    #: which is the failure mode most likely to be mistaken for success.
    test_command: str | None = None
    cycles: int = 10
    agent_turns: int = 2
    model: str | None = None
    objective: str | None = None
    targets: list[str] | None = None
    fitness: bool = True
    coverage_source: str | None = None
    coverage_pytest_args: str | None = None
    #: Accepted only to be refused. These three named host directories the
    #: loop WRITES to and, for the export child, deletes `*.patch` and
    #: `manifest.json` from -- so containing `repo_path` while forwarding these
    #: verbatim left three doors open beside the one being shut (#305). They
    #: are derived server-side now; a request that sets them is rejected rather
    #: than silently ignored, because a caller who names an output directory
    #: and gets a different one is being misled.
    work_root: str | None = None
    report_dir: str | None = None
    export_dir: str | None = None
    genome_models: str | None = None
    roster_size: int = 1
    scout: bool = False


class ReviewDecisionBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    #: #110: the inbox takes the full deterministic decision set — approve /
    #: reject / revise / resume. "deny" stays as the v1 alias of "reject" so
    #: existing clients keep working unchanged.
    decision: Literal["approve", "reject", "revise", "resume", "deny"]
    reason: str | None = None
    #: Accepted only to be refused. Approving a review runs `git am` and opens a
    #: pull request against this path, and it reached that code unvalidated
    #: while the run route next door resolved its `repo_path` through
    #: `rsi_execution_policy` -- so the containment on the run was reachable
    #: around, one route over (#305). A patch belongs to the run that produced
    #: it, so the run's own resolved repository is the only correct answer and
    #: an override has nothing legitimate to express.
    repo_path: str | None = None


# ─── service status ─────────────────────────────────────────────────────


@router.get("/status")
def rsi_status() -> dict:
    from services.rsi import status

    return status()


@router.get("/models")
def available_models() -> dict:
    """Explicitly unsupported (#389).

    This returned a hard-coded catalog baked into the handler — labels and
    quota tiers nothing updated and no deployment configured. The live model
    catalog's owner is the LiteLLM gateway, surfaced at
    `GET /v1/quotas/models`; this route now refuses with `501` rather than
    serve a catalog that drifts from what the gateway actually registers.
    """
    raise HTTPException(
        status_code=501,
        detail="static model catalog removed; the live catalog is GET /v1/quotas/models",
    )


@router.get("/test-profiles")
def rsi_test_profiles() -> dict:
    """The test commands this deployment will run, for the UI to choose from.

    The list is the policy: a caller can only start a run with a name that
    appears here, so this endpoint is also the honest answer to "what can an
    RSI run execute on this host?" (#305).
    """
    try:
        profiles = rsi_execution_policy.test_profiles()
    except rsi_execution_policy.RsiPolicyError as refusal:
        # Kind only — policy messages can name paths/hosts (CodeQL
        # py/stack-trace-exposure). Full detail stays in the server log.
        logger.warning("rsi test-profiles policy refused: %s", refusal)
        raise HTTPException(
            status_code=500,
            detail=f"{type(refusal).__name__}: test profiles unavailable; see server logs",
        ) from refusal
    return {"profiles": [{"name": p.name, "argv": list(p.argv)} for p in profiles]}


# ─── run lifecycle ─────────────────────────────────────────────────────


@router.get("/runs")
def list_runs() -> list[dict]:
    from services.rsi import get_rsi_service

    return get_rsi_service().list_runs()


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict:
    from services.rsi import get_rsi_service

    run = get_rsi_service().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return run.to_dict()


@router.post("/runs")
async def start_run(body: StartRunBody) -> dict:
    from services.rsi import get_rsi_service

    svc = get_rsi_service()
    if body.mode not in ("cleanup", "greenfield"):
        raise HTTPException(status_code=400, detail="mode must be 'cleanup' or 'greenfield'")
    if body.test_command is not None:
        raise HTTPException(
            status_code=400,
            detail=(
                "test_command is no longer accepted — it was executed with a shell on "
                "this host. Pick a test_profile; GET /v1/rsi/test-profiles lists them."
            ),
        )
    if body.mode == "cleanup" and not body.repo_path:
        raise HTTPException(status_code=400, detail="cleanup mode requires repo_path")
    if body.mode == "greenfield" and not svc.available:
        # The tournament path still needs the package in this process. A
        # cleanup run does not: since #509 it is dispatched into an ephemeral
        # runner container, and its capability gate is `require_isolation()`
        # below — demanding an in-process maistro-rsi install for it would
        # keep the Start button broken on every Conductor that ships without
        # the package it no longer imports.
        raise HTTPException(status_code=503, detail="maistro-rsi is not installed in this process")

    caller_paths = [
        name
        for name, value in (
            ("work_root", body.work_root),
            ("report_dir", body.report_dir),
            ("export_dir", body.export_dir),
        )
        if value is not None
    ]
    if caller_paths:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{', '.join(caller_paths)} is no longer accepted — the loop writes to "
                f"these directories, and the export child has its *.patch files and "
                f"manifest.json deleted on each promotion. They are derived from the "
                f"run id under the server's own working root."
            ),
        )

    # Activation before anything else expensive: no contract, no RSI, no probe
    # (#552 slice rsi-activation-contract). A green Docker/image probe proves
    # containment is *available*; only the operator's recorded contract proves
    # this deployment has *decided* to run candidate code. Missing, stale,
    # malformed or incomplete contract evidence refuses here, observably,
    # before any execution.
    try:
        rsi_activation.require_activation()
    except rsi_execution_policy.RsiPolicyError as refused:
        logger.warning("rsi start-run activation refused: %s", refused)
        raise HTTPException(
            status_code=400,
            detail=f"{type(refused).__name__}: run refused; see server logs",
        ) from refused

    # Resolve every execution decision HERE, at the trust boundary, so what the
    # service receives is already the operator's policy rather than the
    # caller's description of it (#305).
    try:
        repo = rsi_execution_policy.resolve_repo(body.repo_path)
        profile = rsi_execution_policy.resolve_test_profile(body.test_profile)
        isolation = rsi_execution_policy.require_isolation()
        # Model identifiers are grammar-validated at THIS boundary, before any
        # launch mounts gateway credentials into the container (#309; the
        # wrapper fixed its own path, the dispatch path is fixed here).
        model = rsi_execution_policy.resolve_model(body.model)
        genome_models = rsi_execution_policy.resolve_genome_roster(body.genome_models)
    except rsi_execution_policy.RsiPolicyError as refusal:
        # Kind only — policy messages can name paths/hosts (CodeQL
        # py/stack-trace-exposure). Full detail stays in the server log.
        logger.warning("rsi start-run policy refused: %s", refusal)
        raise HTTPException(
            status_code=400,
            detail=f"{type(refusal).__name__}: run refused; see server logs",
        ) from refusal

    config = {
        "repo_path": str(repo),
        "test_profile": profile.name,
        "test_argv": list(profile.argv),
        "isolation": isolation,
        "cycles": body.cycles,
        "agent_turns": body.agent_turns,
        "model": model,
        "objective": body.objective,
        "targets": body.targets or [],
        "fitness": body.fitness,
        "coverage_source": body.coverage_source,
        "coverage_pytest_args": body.coverage_pytest_args,
        "genome_models": genome_models,
        "roster_size": body.roster_size,
        "scout": body.scout,
    }
    run = svc.start_run(body.mode, config)
    return run.to_dict()


@router.post("/runs/{run_id}/stop")
def stop_run(run_id: str) -> dict:
    from services.rsi import get_rsi_service

    ok = get_rsi_service().stop_run(run_id)
    if not ok:
        raise HTTPException(status_code=404, detail="run not found or already finished")
    return {"run_id": run_id, "status": "stopped"}


# ─── patch review (trains Ralph) ───────────────────────────────────────


@router.get("/runs/{run_id}/reviews")
def list_reviews(run_id: str) -> dict:
    """List all promotions (kept + flagged) for a run, with their RLPHD data."""
    from services.rsi import get_rsi_service

    run = get_rsi_service().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    report_dir = Path(run.report_dir or "")
    kept_dir = report_dir / "kept"
    flagged_dir = report_dir / "flagged"
    kept = _load_reviews(kept_dir)
    flagged = _load_reviews(flagged_dir)
    return {"kept": kept, "flagged": flagged}


def _locate_review(report_dir: Path, sha: str) -> tuple[dict[str, Any], Path] | None:
    """The review metadata + the directory (kept/ or flagged/) holding it."""
    for d in (report_dir / "kept", report_dir / "flagged"):
        meta = d / f"{sha[:12]}.json"
        if meta.is_file():
            return json.loads(meta.read_text(encoding="utf-8")), d
    return None


def _decided_response(sha: str, review_data: dict[str, Any], decision_file: Path) -> dict[str, Any]:
    """The settled outcome for an already-decided review — no model touch."""
    prior = json.loads(decision_file.read_text(encoding="utf-8"))
    return {
        "sha": sha[:12],
        "decision": prior.get("decision"),
        "target": review_data.get("target", ""),
        "pr_url": None,
        "rlphd_updated": False,
        "weight_delta": {},
        "already_decided": True,
        "resolved_at": prior.get("resolved_at"),
    }


def _apply_review_verb(
    review_dir: Path,
    export_dir: Path,
    state_path: Path,
    sha: str,
    verb: str,
    reason: str,
    review_data: dict[str, Any],
) -> tuple[dict[str, Any], Any]:
    """Apply one verb through the shared core, capturing the RLPHD weight
    delta (for the UI) around the call."""
    from maistro_rsi.promotion_review import (
        RlphdStateStore,
        explain_prediction,
        resolve_review,
    )

    store = RlphdStateStore(state_path)
    action_class = review_data["action_class"]
    before_weights = dict(store.model_for(action_class).feature_weights)
    before_theta = store.theta_for(action_class)
    resolved = resolve_review(review_dir, export_dir, state_path, sha, verb, reason=reason)
    # snapshot after → delta (only a verdict moves the model)
    after_weights = store.model_for(action_class).feature_weights
    after_theta = store.theta_for(action_class)
    weight_delta = {
        "theta": {"before": before_theta, "after": after_theta},
        "weights": {
            k: {"before": before_weights.get(k, 0.0), "after": after_weights.get(k, 0.0)}
            for k in set(before_weights) | set(after_weights)
        },
        # explain the ORIGINAL prediction (why Ralph kept/reverted)
        "prediction_explanation": explain_prediction(review_data["features"], before_weights),
    }
    return weight_delta, resolved


def _review_http_error(sha: str, exc: Exception) -> HTTPException:
    """Map core review errors onto API semantics.

    - FileNotFoundError: nothing to decide on → 404;
    - ValueError: an unknown verb → 400;
    - TypeError: metadata the strict reviewer parser cannot read (a foreign
      or pre-schema file) → 409 — refused, not half-applied: a decision made
      on evidence the reviewer cannot parse would be undeterministic.
    """
    # Kind-only public text (CodeQL py/stack-trace-exposure). Exception
    # messages can name paths or review metadata contents; keep them in logs.
    if isinstance(exc, FileNotFoundError):
        return HTTPException(
            status_code=404,
            detail=f"{type(exc).__name__}: review not found; see server logs",
        )
    if isinstance(exc, ValueError):
        return HTTPException(
            status_code=400,
            detail=f"{type(exc).__name__}: review decision refused; see server logs",
        )
    return HTTPException(
        status_code=409,
        detail=(
            f"{type(exc).__name__}: review metadata unreadable for {sha[:12]}; see server logs"
        ),
    )


def _require_activation_for_approval() -> None:
    """Approve is the one review verb that lands RSI output on a real checkout
    (`git am` + PR), so it needs the same recorded activation contract a run
    start needs (#552 slice rsi-activation-contract). Extracted so the route
    handler stays under its complexity budget; the refusal happens BEFORE the
    decision file or the model is touched — no half-applied state."""
    try:
        rsi_activation.require_activation()
    except rsi_execution_policy.RsiPolicyError as refused:
        logger.warning("rsi review approve activation refused: %s", refused)
        raise HTTPException(
            status_code=400,
            detail=f"{type(refused).__name__}: review decision refused; see server logs",
        ) from refused


@router.post("/runs/{run_id}/reviews/{sha}")
async def decide_review(run_id: str, sha: str, body: ReviewDecisionBody) -> dict:
    """Rule on a promotion in the review inbox (#110).

    Deterministic per verb: approve/reject are verdicts (train RLPHD, settle
    the item; approve also opens a PR); revise sends the candidate back for
    another attempt (slot stays open, nothing trained or exported); resume
    re-queues the reverted patch for harvest WITHOUT a verdict (review stays
    open). The file-level mechanics live in ``maistro_rsi.promotion_review``
    so the CLI, this API and any future surface cannot drift apart.
    """
    from services.rsi import get_rsi_service

    from maistro_rsi.promotion_review import normalize_decision

    run = get_rsi_service().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    report_dir = Path(run.report_dir or "")
    state_path = report_dir / "rlphd_state.json"
    verb = normalize_decision(body.decision)

    located = _locate_review(report_dir, sha)
    if located is None:
        raise HTTPException(status_code=404, detail=f"no review for sha {sha[:12]}")
    review_data, review_dir = located
    if not {"action_class", "features", "predicted_p", "theta"} <= set(review_data):
        # Metadata the strict reviewer parser cannot read (a foreign or
        # pre-schema file). Refused, not half-applied: a decision made on
        # evidence the reviewer cannot parse would be undeterministic.
        raise HTTPException(status_code=409, detail=f"review metadata unreadable for {sha[:12]}")

    if body.repo_path is not None:
        raise HTTPException(
            status_code=400,
            detail=(
                "repo_path is no longer accepted here — approving a review applies "
                "the patch and opens a pull request against the repository the run "
                "was authorized for, which the run already recorded. Refused rather "
                "than ignored: a caller who names a repository and gets a different "
                "one is being misled."
            ),
        )

    # ── 0. idempotency: a decided review is settled ──
    # Every POST used to retrain Ralph before checking for an existing
    # decision, so a double-click or client retry applied the same feature
    # vector repeatedly (drifting weights and theta) and could overwrite an
    # earlier decision with the opposite one. First decision wins; repeats get
    # the recorded outcome back without touching the model.
    decision_file = review_dir / f"{sha[:12]}.decision.json"
    if decision_file.exists():
        return _decided_response(sha, review_data, decision_file)

    # ── 1. activation gate on the production-reaching verb, then apply the
    # verb through the shared core, capturing the RLPHD delta ──
    if verb == "approve":
        _require_activation_for_approval()
    try:
        weight_delta, resolved = _apply_review_verb(
            review_dir,
            report_dir / "export",
            state_path,
            sha,
            verb,
            body.reason or "",
            review_data,
        )
    except (FileNotFoundError, ValueError, TypeError) as exc:
        raise _review_http_error(sha, exc) from exc
    trained = verb in ("approve", "reject")

    # ── 2. on approve: open a PR ──
    pr_url = None
    if verb == "approve":
        patch_file = review_dir / f"{sha[:12]}.patch"
        repo = run.config.get("repo_path", "")
        if patch_file.is_file() and repo:
            pr_url = await _create_pr_from_patch(patch_file, sha, review_data, repo)

    return {
        "sha": sha[:12],
        "decision": verb,
        "target": review_data.get("target", ""),
        "pr_url": pr_url,
        "rlphd_updated": trained,
        "weight_delta": weight_delta,
        "resumed": resolved.resumed if (verb == "resume" and resolved) else None,
        "revision": resolved.revision if (verb == "revise" and resolved) else None,
    }


@router.get("/runs/{run_id}/rlphd")
def get_rlphd_state(run_id: str) -> dict:
    """Current Ralph state — theta + feature weights."""
    from services.rsi import get_rsi_service

    run = get_rsi_service().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    state_path = Path(run.report_dir or "") / "rlphd_state.json"
    if not state_path.is_file():
        return {"thetas": {}, "models": {}, "decisions": 0}
    return json.loads(state_path.read_text(encoding="utf-8"))


# ─── helpers ───────────────────────────────────────────────────────────


def _load_reviews(directory: Path) -> list[dict]:
    if not directory.is_dir():
        return []
    out = []
    for meta_file in sorted(directory.glob("*.json")):
        # Decision/event sidecars are bookkeeping, not inbox items.
        if meta_file.name.endswith((".decision.json", ".revise.json", ".resume.json")):
            continue
        decision_file = meta_file.with_suffix(".decision.json")
        resolved = decision_file.exists()
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            data["resolved"] = resolved
            data["decision"] = (
                json.loads(decision_file.read_text(encoding="utf-8")).get("decision")
                if resolved
                else None
            )
            # include the patch diff for preview
            patch_file = directory / f"{data['sha'][:12]}.patch"
            if patch_file.is_file():
                diff = patch_file.read_text(encoding="utf-8")
                data["diff"] = diff[:4000]
                data["diff_lines"] = diff.count("\n")
            out.append(data)
        except (OSError, json.JSONDecodeError, TypeError):
            continue
    return out


async def _create_pr_from_patch(
    patch_file: Path, sha: str, review_data: dict, repo_path: str
) -> str | None:
    """Apply a patch to a fresh branch and open a PR via gh."""
    # SECURITY-REVIEW: fixed argv list (no shell=True) against server-resolved repo_path;
    # offloaded via asyncio.to_thread so git/gh subprocess I/O never blocks the event loop.
    try:
        short_sha = sha[:12]
        target = review_data.get("target", "improvement")
        branch_name = f"rsi/{short_sha}"
        result = await asyncio.to_thread(
            subprocess.run,
            ["git", "checkout", "-b", branch_name],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            return None
        am = await asyncio.to_thread(
            subprocess.run,
            ["git", "am", "--3way", str(patch_file)],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if am.returncode != 0:
            # A conflicting patch used to fall through to push/PR anyway,
            # leaving the operator's checkout stuck mid-`git am`. Abort to
            # restore the original branch state, clean up, and report failure.
            await asyncio.to_thread(
                subprocess.run,
                ["git", "am", "--abort"],
                cwd=repo_path,
                capture_output=True,
                timeout=30,
            )
            await asyncio.to_thread(
                subprocess.run,
                ["git", "checkout", "-"],
                cwd=repo_path,
                capture_output=True,
                timeout=30,
            )
            await asyncio.to_thread(
                subprocess.run,
                ["git", "branch", "-D", branch_name],
                cwd=repo_path,
                capture_output=True,
                timeout=30,
            )
            return None
        await asyncio.to_thread(
            subprocess.run,
            ["git", "push", "-u", "origin", branch_name],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=60,
        )
        title = f"RSI: {Path(target).name} ({short_sha})"
        body_text = (
            f"Self-improvement patch for `{target}`.\n\nComposite: {review_data.get('note', 'N/A')}"
        )
        pr_result = await asyncio.to_thread(
            subprocess.run,
            ["gh", "pr", "create", "--title", title, "--body", body_text, "--label", "rsi"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if pr_result.returncode == 0:
            return pr_result.stdout.strip()
    except Exception:
        pass
    return None
