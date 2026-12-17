"""DAG-run live state API — list, detail, SSE event stream.

Day 6 v0 deliverable. Frontend DagBuilder.tsx (or a sibling RunViewer
page) consumes:
  GET /v1/dag-runs               — list recent runs + summary node states
  GET /v1/dag-runs/{id}          — single run with full event log
  GET /v1/dag-runs/{id}/events   — SSE stream of live events
  GET /v1/dag-runs/{id}/time-travel            — durable event-sequence timeline (#1615)
  GET /v1/dag-runs/{id}/time-travel/{n}        — inspect-only view at position n (#1615)
  POST /v1/dag-runs/{id}/time-travel/{n}/fork  — fork a child Run at n with a reason (#1615)

SSE is the live-update path. Frontend opens the stream when the user
clicks "View live run" on the Fleet pulse page; updates the react-flow
node states in real time.

Every response is scoped (#1174): the routes read through
`services.dag_run_inspection`, which authorizes at the caller's canonical
Workspace boundary — the same authority the workspace/agents routes use —
before any metadata, event, existence signal, or stream is served. A run
outside that boundary is indistinguishable from a run that does not exist.
Authentication happens in AuthMiddleware; it is not authorization.

The routes hold no import of the projection storage at all (#65, the
`Conductor canonical inspection plane` parity dependency): the list, the
detail, the retention bounds, and the SSE subscription all go through the
inspection seam, so there is exactly one authorization door and no second
path a future handler could take around it. The cancel control additionally
clears the canonical mutation boundary (`RunStoreBoundary.require_run_mutation`)
over the same store triple: read visibility admits members, never lifecycle
writes (#1152, #2466).
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from services import engine as engine_service
from services.dag_run_inspection import (
    CanonicalReaderUnavailable,
    can_inspect_run,
    close_event_subscription,
    event_subscription,
    list_visible_runs,
    retention_bounds,
    visible_run_detail,
)
from services.dag_run_time_travel import (
    TimeTravelSpineUnavailable,
    fork_at_sequence,
    time_travel_inspection,
    time_travel_timeline,
)
from services.request_principal import require_actor_id
from services.workspace_authority import member_role

from maistro.builders.hunk_apply import DiffHunk, HunkDecision, apply_selected_hunks
from maistro.graph.durable_runs.time_travel import (
    SequenceOutOfRangeError,
    StateHistoryIntegrityError,
    UnknownGraphRunError,
)
from maistro.runs.lineage import export_run_evidence_bundle
from maistro.runs.store import RunNotFound
from routes.audit import log_audit

router = APIRouter(tags=["dag-runs"])


class CancelAttemptReceipt(BaseModel):
    """Per-attempt cancellation evidence from the canonical execution spine (#1242)."""

    attempt_id: str
    node_run_id: str
    status: str
    disposition: str
    owner: str | None = None
    runtime_id: str | None = None
    diagnosis: str


class CancelRunResponse(BaseModel):
    """Typed receipt for canonical Run cancellation (#1036, #1242)."""

    run_id: str
    status: str
    cancelled: bool
    stop_confirmed: bool
    disposition: str
    cause: str
    diagnosis: str
    attempts: list[CancelAttemptReceipt] = Field(default_factory=list)


HunkDecisionInput = Literal["accept", "reject", "edit", "accepted", "rejected", "edited"]

_HUNK_DECISION_MAP: dict[str, HunkDecision] = {
    "accept": HunkDecision.ACCEPT,
    "accepted": HunkDecision.ACCEPT,
    "reject": HunkDecision.REJECT,
    "rejected": HunkDecision.REJECT,
    "edit": HunkDecision.EDIT,
    "edited": HunkDecision.EDIT,
}

_AUTHORIZED_RUN_WORKTREES: dict[str, Path] = {}


def register_run_worktree(run_id: str, worktree_root: Path | str) -> Path:
    """Register an authorized server-side worktree root for one Run."""
    # SECURITY-REVIEW: Only trusted server-side run setup / tests may register
    # an authorized worktree root; HTTP callers can never introduce arbitrary roots.
    resolved = Path(os.path.realpath(Path(worktree_root)))
    _AUTHORIZED_RUN_WORKTREES[run_id] = resolved
    return resolved


def clear_registered_run_worktrees_for_tests() -> None:
    """Clear registered run worktree bindings between tests."""
    _AUTHORIZED_RUN_WORKTREES.clear()


class HunkSpecBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    text: str = Field(min_length=1)


class ApplyHunksRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_header: str = Field(min_length=1)
    hunks: list[HunkSpecBody] = Field(min_length=1)
    decisions: dict[int, HunkDecisionInput] = Field(default_factory=dict)
    confirmed: bool = False
    worktree_root: str | None = None


class ApplyHunksResponse(BaseModel):
    run_id: str
    applied: bool
    applied_indices: list[int]
    rejected_indices: list[int]
    edited_indices: list[int]
    decisions: dict[str, str]


def _validate_file_header_safe(file_header: str) -> None:
    # SECURITY-REVIEW: Reject path traversal or absolute patch targets before
    # invoking `git apply` inside the authorized run worktree.
    for line in file_header.splitlines():
        stripped = line.strip()
        if not (
            stripped.startswith("--- ")
            or stripped.startswith("+++ ")
            or stripped.startswith("diff --git ")
        ):
            continue
        if "\x00" in stripped:
            raise HTTPException(status_code=400, detail="invalid patch header")
        tokens = stripped.split()[1:]
        for tok in tokens:
            if tok == "/dev/null":
                continue
            cleaned = tok[2:] if tok.startswith(("a/", "b/")) else tok
            parts = cleaned.replace("\\", "/").split("/")
            if cleaned.startswith("/") or ".." in parts:
                raise HTTPException(
                    status_code=400,
                    detail="patch header path must stay relative within the worktree",
                )


def _extract_worktree_strings(mapping: dict[str, Any], fields: tuple[str, ...]) -> list[str | Path]:
    found: list[str | Path] = []
    for field_name in fields:
        val = mapping.get(field_name)
        if isinstance(val, (str, Path)) and str(val).strip():
            found.append(val)
    return found


def _detail_worktree_candidates(detail: dict[str, Any]) -> list[str | Path]:
    candidates = _extract_worktree_strings(detail, ("worktree_root", "worktree", "workspace_path"))
    events = detail.get("events")
    if isinstance(events, list):
        for ev in events:
            if not isinstance(ev, dict):
                continue
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
            candidates.extend(_extract_worktree_strings(payload, ("worktree_root", "worktree")))
    return candidates


async def _canonical_run_worktree_candidates(canonical_run_id: str) -> list[str | Path]:
    if not canonical_run_id:
        return []
    try:
        engine = engine_service.get_engine()
        run_store = getattr(engine, "run_store", None)
    except RuntimeError:
        return []
    if run_store is None:
        return []
    try:
        canonical_run = await run_store.get_run(canonical_run_id)
    except RunNotFound:
        return []
    provenance = getattr(canonical_run, "provenance", None)
    if not isinstance(provenance, dict):
        return []
    return _extract_worktree_strings(provenance, ("worktree_root", "worktree", "workspace_path"))


async def _collect_authorized_worktree_roots(
    detail: dict[str, Any],
    run_id: str,
) -> list[Path]:
    # SECURITY-REVIEW: Gather authorized worktree roots strictly from server-side
    # bindings, run detail provenance, or canonical Run/Attempt metadata — never
    # trusting arbitrary paths supplied by the HTTP client.
    canonical_run_id = str(detail.get("canonical_run_id") or run_id)
    raw_candidates: list[str | Path] = [
        _AUTHORIZED_RUN_WORKTREES[key]
        for key in (run_id, canonical_run_id)
        if key in _AUTHORIZED_RUN_WORKTREES
    ]
    raw_candidates.extend(_detail_worktree_candidates(detail))
    raw_candidates.extend(await _canonical_run_worktree_candidates(canonical_run_id))

    resolved_roots: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_candidates:
        resolved = Path(os.path.realpath(Path(raw)))
        if resolved.is_dir() and resolved not in seen:
            seen.add(resolved)
            resolved_roots.append(resolved)
    return resolved_roots


async def _resolve_authorized_worktree_root(
    detail: dict[str, Any],
    run_id: str,
    requested_root: str | None,
) -> Path:
    # SECURITY-REVIEW: Enforce strict realpath containment within an authorized
    # worktree root for this Run; arbitrary client paths always fail closed (403).
    authorized_roots = await _collect_authorized_worktree_roots(detail, run_id)
    if requested_root is not None:
        if not requested_root.strip():
            raise HTTPException(status_code=400, detail="worktree_root must be non-empty")
        candidate = Path(os.path.realpath(Path(requested_root)))
        if not authorized_roots:
            raise HTTPException(
                status_code=403,
                detail="worktree_root is not authorized for this run",
            )
        if not candidate.is_dir() or not any(
            candidate == root or candidate.is_relative_to(root) for root in authorized_roots
        ):
            raise HTTPException(
                status_code=403,
                detail="worktree_root is not authorized for this run",
            )
        return candidate

    if not authorized_roots:
        raise HTTPException(
            status_code=409,
            detail="no authorized worktree attached to this run",
        )
    return authorized_roots[0]


def _user_id(request: Request) -> str:
    """Principal for this request — set by AuthMiddleware on every /v1/ path.

    The explicit refusal mirrors routes/feedback.py: a handler that cannot
    name its principal must fail closed rather than guess, because every
    response below is scoped to that principal's Workspace universe (#1174).
    """
    return require_actor_id(request)


@router.get("")
async def list_runs(request: Request, limit: int = 25) -> list[dict[str, Any]]:
    uid = _user_id(request)
    return await list_visible_runs(uid, limit=max(1, min(limit, 100)))


@router.get("/retention")
def retention() -> dict[str, Any]:
    """What this deployment keeps, and whether it keeps it across a restart.

    A separate endpoint rather than a field on the list, which would change
    that response from an array to an object and break every existing reader.

    It exists because the bound was invisible: a `maxlen=100` deque behind a
    page headed "Live DAG Runs" with a "Recent runs" sidebar, discarding the
    101st run and every run at restart, with nothing anywhere saying so
    (#697, and the rule #333 set for exactly this).

    Declared before `/{run_id}`: FastAPI matches in definition order, so the
    parameterised route would otherwise swallow this path and answer
    "run not found" for it.

    Deployment-level constants, not run data: no principal is read and no
    per-run scoping applies, exactly as before (#1174 scoped the run-bearing
    routes, not this description of the store's bounds).
    """
    return retention_bounds()


async def _resolve_visible_detail(uid: str, run_id: str) -> dict[str, Any]:
    """Resolve one visible Run or map seam refusals to 404 / sanitized 503 (#1036)."""
    try:
        detail = await visible_run_detail(uid, run_id)
    except CanonicalReaderUnavailable:
        raise HTTPException(
            status_code=503, detail="canonical execution spine unavailable"
        ) from None
    if detail is None:
        # Same answer for "no such run" and "not in your Workspace universe":
        # a scoped refusal must not confirm that an out-of-scope run exists.
        raise HTTPException(status_code=404, detail="run not found")
    return detail


@router.post("/{run_id}/cancel", response_model=CancelRunResponse)
async def cancel_run(run_id: str, request: Request) -> dict[str, Any]:
    """Cancel through the canonical Run/Attempt execution seam.

    Read visibility never admits a lifecycle write (#1152, #2466): before any
    cancellation state change or physical work, the canonical target Run is
    resolved through the shared `RunStoreBoundary` mutation gate -- the same
    initiator/administrator rule maistro-server's cancel route applies -- so
    only the Run's initiating principal or a Workspace administrator gets
    through, and a projection row cannot delegate write authority across
    Workspaces (its canonical link is honoured only when the Run is filed in
    the row's own Workspace, the same attribution rule the read overlay
    applies). The gate resolves through the wired reader triple the
    inspection reads answer from; without a wired scoped reader it degrades
    to the embedded Workspace authority, whose refusals stay fail-closed.
    Absent, foreign, unadministered and mismatched-link targets all answer
    the seam's one non-disclosing 404 with no Run/NodeRun/Attempt write and
    no provider stop signal; an unreachable canonical authority answers the
    spine-unavailable 503 instead.

    The response separates two facts that used to be collapsed into
    ``cancelled`` (#1242). ``cancelled``/``status`` are the canonical logical
    fence -- the authority that refuses a late provider success --
    ``stop_confirmed`` is the physical one, and it is False whenever the
    Attempt is live under a worker this replica cannot signal: Conductor then
    reports ``stop_pending`` with a diagnosis instead of a stop nobody
    observed. The mutation gate above is #2466's contract; the receipt below
    reports truthfully about what the fence did and did not stop.
    """
    uid = _user_id(request)
    detail = await _resolve_visible_detail(uid, run_id)

    from services.engine import get_engine
    from services.workspace_authority import EmbeddedRuntimeUnavailable, canonical_workspace_store

    from maistro.runs.scoped_reads import RunNotVisible
    from maistro.runs.service import RunExecutionService
    from maistro.runs.store_boundary import RunStoreBoundary
    from maistro.runtime import PythonExecutionRuntime

    try:
        engine = get_engine()
    except RuntimeError:
        raise HTTPException(
            status_code=503, detail="canonical execution spine unavailable"
        ) from None
    store = getattr(engine, "run_store", None)
    reader = getattr(engine, "run_reader", None)
    if store is None:
        raise HTTPException(status_code=503, detail="canonical execution spine unavailable")
    canonical_run_id = str(detail.get("canonical_run_id") or run_id)
    try:
        if reader is None:
            # Degraded bridge: a run store without its wired scoped reader.
            # There is no wired truth to diverge from, so the #2466 mutation
            # gate runs over the embedded fallback Workspace authority; its
            # refusals stay fail-closed 404s (a projection row naming no
            # canonical Run is not cancellable, and must not read as 503).
            workspace_store = await canonical_workspace_store()
            boundary = RunStoreBoundary(store, workspace_store, workspace_store.project_store)
        else:
            # The mutation gate resolves the target through exactly the wired
            # stores the inspection read above answered from: the engine
            # bridge's reader triple -- the same objects the Container wires
            # (and maistro-server hands `RunStoreBoundary` directly).
            # Re-deriving a second authority when a reader IS wired -- e.g.
            # the embedded fallback Workspace store's default Project store,
            # which has never heard of the spine-wired Projects -- would
            # refuse an initiator the route had just authorized to read
            # (#2466; pinned by the cross-product parity scenario, where the
            # gate's re-derived Project store answered RunNotVisible for the
            # producer's own Run).
            boundary = RunStoreBoundary(
                reader.run_store, reader.workspace_store, reader.project_store
            )
        run = await boundary.require_run_mutation(canonical_run_id, principal_id=uid)
    except RunNotVisible as exc:
        # Absent, foreign, and initiator/admin-refused targets are the same
        # non-disclosing 404 the read seam answers with (#1152).
        raise HTTPException(status_code=404, detail="run not found") from exc
    except EmbeddedRuntimeUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="canonical execution spine unavailable"
        ) from exc
    # Projection-to-Run association (#2466): a row filed in one Workspace
    # cannot delegate mutation of a canonical Run filed in another, even when
    # the caller is authorized against that Run's own Workspace -- the read
    # seam already refuses to attribute a cross-link's lifecycle to this row,
    # so the control route must not act on it either. The direct canonical
    # route remains open to whoever the mutation gate admits.
    if run.workspace_id != str(detail.get("workspace_id") or ""):
        raise HTTPException(status_code=404, detail="run not found")
    try:
        cancellation = await RunExecutionService(
            store=store,
            runtime=PythonExecutionRuntime(),
        ).cancel_run_receipt(run.run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="run not found") from exc
    log_audit(
        "dag_run_cancel",
        uid,
        target=cancellation.run_id,
        detail={
            "requested_run_id": run_id,
            "workspace_id": run.workspace_id,
            "status": cancellation.run_status.value,
            "cancelled": cancellation.fenced,
            "stop_confirmed": cancellation.stop_confirmed,
            "disposition": cancellation.disposition.value,
            "cause": cancellation.cause.value,
        },
    )
    return {
        "run_id": cancellation.run_id,
        "status": cancellation.run_status.value,
        "cancelled": cancellation.fenced,
        "stop_confirmed": cancellation.stop_confirmed,
        "disposition": cancellation.disposition.value,
        "cause": cancellation.cause.value,
        "diagnosis": cancellation.diagnosis,
        "attempts": [row.model_dump(mode="json") for row in cancellation.attempts],
    }


@router.post("/{run_id}/hunks/apply", response_model=ApplyHunksResponse)
async def apply_run_hunks(
    run_id: str,
    body: ApplyHunksRequest,
    request: Request,
) -> dict[str, Any]:
    """Apply human-confirmed diff hunks to an authorized Run worktree (Seam 4).

    Strictly scoped via ``visible_run_detail`` (404 outside Workspace boundary)
    and canonical Workspace role check (403 for read-only viewer role). Requires
    explicit ``confirmed=True`` and validates ``worktree_root`` strictly inside
    a server-authorized worktree for this Run before calling
    ``maistro.builders.hunk_apply.apply_selected_hunks``.
    """
    # SECURITY-REVIEW: Fail-closed scoping (visible_run_detail -> 404 outside
    # Workspace), viewer-role write denial (403), explicit confirmation gate
    # (409), patch-header traversal check (400), and realpath worktree pinning.
    uid = _user_id(request)
    detail = await _resolve_visible_detail(uid, run_id)
    workspace_id = str(detail.get("workspace_id") or "")
    role = await member_role(uid, workspace_id) if workspace_id else None
    if role is None:
        raise HTTPException(status_code=404, detail="run not found")
    if role == "viewer":
        raise HTTPException(
            status_code=403,
            detail="viewers can inspect Run diffs but cannot apply hunks",
        )

    if not body.confirmed:
        raise HTTPException(
            status_code=409,
            detail="human confirmation is required before applying hunks",
        )

    _validate_file_header_safe(body.file_header)
    repo_root = await _resolve_authorized_worktree_root(detail, run_id, body.worktree_root)

    diff_hunks = [
        DiffHunk(index=h.index, text=h.text if h.text.endswith("\n") else f"{h.text}\n")
        for h in body.hunks
    ]
    valid_indices = {h.index for h in diff_hunks}

    normalized: dict[int, HunkDecision] = {}
    for idx, raw_decision in body.decisions.items():
        if idx not in valid_indices:
            raise HTTPException(
                status_code=400,
                detail=f"decision references unknown hunk index {idx}",
            )
        normalized[idx] = _HUNK_DECISION_MAP[raw_decision]

    accepted_indices = {
        idx
        for idx, decision in normalized.items()
        if decision in (HunkDecision.ACCEPT, HunkDecision.EDIT)
    }
    rejected_indices = {
        idx for idx, decision in normalized.items() if decision is HunkDecision.REJECT
    }
    edited_indices = {idx for idx, decision in normalized.items() if decision is HunkDecision.EDIT}

    if not accepted_indices:
        raise HTTPException(status_code=400, detail="no accepted hunks selected")

    try:
        apply_selected_hunks(
            repo_root,
            file_header=body.file_header,
            hunks=diff_hunks,
            accepted=accepted_indices,
            confirmed=True,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    log_audit(
        "dag_run_hunks_applied",
        uid,
        target=run_id,
        detail={
            "workspace_id": workspace_id,
            "applied_indices": sorted(accepted_indices),
            "rejected_indices": sorted(rejected_indices),
            "edited_indices": sorted(edited_indices),
        },
    )
    return {
        "run_id": run_id,
        "applied": True,
        "applied_indices": sorted(accepted_indices),
        "rejected_indices": sorted(rejected_indices),
        "edited_indices": sorted(edited_indices),
        "decisions": {str(idx): decision.value for idx, decision in sorted(normalized.items())},
    }


@router.get("/{run_id}/evidence")
async def get_run_evidence(run_id: str, request: Request) -> dict[str, Any]:
    """Export a lock-free read-only evidence bundle for one visible Run (Slice 1C).

    Authorized strictly via ``visible_run_detail`` at the caller's canonical
    Workspace boundary (404 outside membership, 503 if canonical ``RunStore``
    is unavailable). Never acquires write locks or coerces missing cost to 0.0.
    """
    uid = _user_id(request)
    detail = await _resolve_visible_detail(uid, run_id)
    try:
        engine = engine_service.get_engine()
    except RuntimeError:
        raise HTTPException(
            status_code=503, detail="canonical execution spine unavailable"
        ) from None
    store = getattr(engine, "run_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="canonical execution spine unavailable")

    canonical_run_id = str(detail.get("canonical_run_id") or run_id)
    try:
        bundle = await export_run_evidence_bundle(store, canonical_run_id)
    except RunNotFound as exc:
        raise HTTPException(status_code=404, detail="run not found") from exc

    if bundle.workspace_id != str(detail.get("workspace_id") or ""):
        raise HTTPException(status_code=404, detail="run not found")
    return bundle.as_dict()


@router.get("/{run_id}")
async def get_run(run_id: str, request: Request) -> dict[str, Any]:
    uid = _user_id(request)
    return await _resolve_visible_detail(uid, run_id)


class TimeTravelForkRequest(BaseModel):
    """The reason a fork exists -- required, and durable on the child Run."""

    reason: str = Field(min_length=1)


def _time_travel_read_error(exc: Exception) -> HTTPException:
    """Map the #1612 fail-closed refusals to honest HTTP answers.

    The caller already passed the scoped read seam, so these refusals are
    about the Run's durable history, not its existence: an unknown or
    out-of-range position is a 404 naming the recorded bounds, and tampered
    or pruned evidence is a 409 -- never a reconstructed state nobody
    persisted.
    """
    if isinstance(exc, UnknownGraphRunError):
        return HTTPException(status_code=404, detail="no durable Graph timeline for run")
    if isinstance(exc, SequenceOutOfRangeError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, StateHistoryIntegrityError):
        return HTTPException(status_code=409, detail=str(exc))
    raise exc  # pragma: no cover - unexpected errors stay unexpected


@router.get("/{run_id}/time-travel")
async def get_time_travel_timeline(run_id: str, request: Request) -> dict[str, Any]:
    """Lineage timeline keyed by the Run's durable event sequence (#1615).

    Read-only projection of the #1612 timeline: one row per recorded state
    position, plus the fence decisions the current state carries and the fork
    provenance when this Run is itself a fork. Scoped like every run-bearing
    read (#1174); a bridge-less deployment answers 503, never a fabricated
    history from the projection.
    """
    uid = _user_id(request)
    try:
        timeline = await time_travel_timeline(uid, run_id)
    except TimeTravelSpineUnavailable:
        raise HTTPException(
            status_code=503, detail="canonical execution spine unavailable"
        ) from None
    if timeline is None:
        raise HTTPException(status_code=404, detail="run not found")
    return timeline


@router.get("/{run_id}/time-travel/{sequence}")
async def get_time_travel_inspection(
    run_id: str, sequence: int, request: Request
) -> dict[str, Any]:
    """Inspect-only view at event position ``sequence`` (#1615, via #1612).

    Goal/Rubric revisions, the eval-on-Run score rows recorded at or before
    the epoch, artifact refs from the loaded state's blackboard, and the
    fence decisions that state carries. Writes nothing, claims no lease,
    starts no work.
    """
    uid = _user_id(request)
    try:
        inspection = await time_travel_inspection(uid, run_id, sequence)
    except TimeTravelSpineUnavailable:
        raise HTTPException(
            status_code=503, detail="canonical execution spine unavailable"
        ) from None
    except (UnknownGraphRunError, SequenceOutOfRangeError, StateHistoryIntegrityError) as exc:
        raise _time_travel_read_error(exc) from exc
    if inspection is None:
        raise HTTPException(status_code=404, detail="run not found")
    return inspection


@router.post("/{run_id}/time-travel/{sequence}/fork")
async def fork_time_travel(
    run_id: str, sequence: int, payload: TimeTravelForkRequest, request: Request
) -> dict[str, Any]:
    """Fork a child Run at ``sequence`` with a reason (#1615, via #1612).

    A lifecycle mutation, so read visibility never admits it: the same
    ``RunStoreBoundary.require_run_mutation`` gate the cancel control clears
    (initiator or Workspace administrator, #2466), plus the projection-to-Run
    Workspace attribution check. The fork creates a QUEUED child carrying the
    historical state and the fork provenance fact; the source Run is never
    written and no work starts -- resuming the child is a separate, explicit
    act through the ordinary durable executor.
    """
    uid = _user_id(request)
    try:
        receipt = await fork_at_sequence(uid, run_id, sequence, payload.reason)
    except TimeTravelSpineUnavailable:
        raise HTTPException(
            status_code=503, detail="canonical execution spine unavailable"
        ) from None
    except (UnknownGraphRunError, SequenceOutOfRangeError, StateHistoryIntegrityError) as exc:
        raise _time_travel_read_error(exc) from exc
    except ValueError as exc:
        # A blank reason is a refused fork, not a server error (#1612).
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if receipt is None:
        raise HTTPException(status_code=404, detail="run not found")
    return receipt


def _resync_frame(run_id: str, last_seq: int, current_seq: int) -> str:
    """The explicit discontinuity marker (#1183).

    A full bounded subscriber queue drops events; a trimmed run buffer loses
    the oldest history. Neither may reach the client as silence: the next
    delivered event is preceded by a resync that says how many events were
    lost and where durable truth lives, so a consumer can converge on the
    canonical Run instead of believing a contiguous stream that isn't.
    """
    payload = {
        "run_id": run_id,
        "last_seq": last_seq,
        "resumed_at": current_seq,
        "missed": max(0, current_seq - last_seq - 1),
        "recover": f"GET /v1/dag-runs/{run_id}",
    }
    return f"event: pm_resync\ndata: {json.dumps(payload)}\n\n"


async def _is_stream_authorized(uid: str, run_id: str) -> bool:
    """Re-check stream membership; fail closed if canonical lookup errors."""
    try:
        return await can_inspect_run(uid, run_id)
    except CanonicalReaderUnavailable:
        return False


async def _next_authorized_event(uid: str, run_id: str, q: asyncio.Queue[Any]) -> tuple[bool, Any]:
    """One wait cycle: (stream_alive, event_or_none).

    `alive=False` ends the stream. `event=None` with `alive=True` is an idle
    tick: poll the canonical Workspace boundary even when the run is idle
    (otherwise revocation leaves an open stream authorized until the next
    event arrives) and let the caller emit its keepalive comment.
    """
    # Membership can be revoked while q.get() is waiting. Check before
    # waiting so a queued event is not exposed after the last successful
    # authorization check.
    if not await _is_stream_authorized(uid, run_id):
        return False, None
    try:
        ev = await asyncio.wait_for(q.get(), timeout=15.0)
    except TimeoutError:
        if not await _is_stream_authorized(uid, run_id):
            return False, None
        return True, None
    # Do not yield an event that was queued before membership was revoked
    # while this connection was waiting for it.
    if not await _is_stream_authorized(uid, run_id):
        return False, None
    return True, ev


async def _event_generator(*, uid: str, run_id: str, request: Request):
    q: asyncio.Queue[Any] | None = None
    # Highest event seq delivered on this stream. Events carry their per-run
    # sequence number (#1183); a delivered seq that jumps past `last_seq + 1`
    # means the bounded queue dropped events, and the consumer is told.
    last_seq = 0
    try:
        # The subscription is taken through the inspection seam, which
        # re-checks authorization before the queue exists: the response may
        # have been created after the route's admission check but before this
        # generator is first resumed, and an abandoned response must not
        # leave an unauthorized live queue behind (#1174, via #65's seam).
        q = await event_subscription(uid, run_id)
        if q is None:
            return

        # Helpful preamble + keepalive comment so corp proxies don't kill idle
        # SSE. It contains no run data, but is emitted only while the
        # subscription is still authorized.
        yield ": connected\n\n"
        while True:
            if await request.is_disconnected():
                break
            alive, ev = await _next_authorized_event(uid, run_id, q)
            if not alive:
                break
            if ev is None:
                yield ": keepalive\n\n"  # SSE comment line; ignored by clients
                continue
            if ev.seq > last_seq + 1:
                # Covers both discontinuity sources: the subscriber queue
                # overflowed while this consumer was slow, or the replayed
                # buffer begins past seq 1 because the run's bounded history
                # was trimmed before we subscribed (#1183).
                yield _resync_frame(run_id, last_seq, ev.seq)
            if ev.seq > last_seq:
                last_seq = ev.seq
            payload = {
                "event_type": ev.event_type,
                "role": ev.role,
                "capability": ev.capability,
                "payload": ev.payload,
                "timestamp": ev.timestamp,
                "seq": ev.seq,
            }
            yield f"event: {ev.event_type}\ndata: {json.dumps(payload)}\n\n"
    finally:
        if q is not None:
            close_event_subscription(run_id, q)


@router.get("/{run_id}/events")
async def stream_run_events(run_id: str, request: Request) -> StreamingResponse:
    """SSE stream of pm_node_* events for one run. Cancels when the client
    disconnects. Replays any already-buffered events first so late
    subscribers see the full run state."""
    uid = _user_id(request)
    # Scope authorization happens HERE, before the subscription queue exists
    # and before anything is streamed or replayed into it (#1174). An
    # out-of-scope id gets the same 404 a missing run gets. The generator
    # re-checks when it actually subscribes, so the queue can outlive neither
    # the admission decision nor a membership revocation in between.
    try:
        allowed = await can_inspect_run(uid, run_id)
    except CanonicalReaderUnavailable:
        raise HTTPException(
            status_code=503, detail="canonical execution spine unavailable"
        ) from None
    if not allowed:
        raise HTTPException(status_code=404, detail="run not found")

    return StreamingResponse(
        _event_generator(uid=uid, run_id=run_id, request=request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable proxy buffering for live SSE
        },
    )
