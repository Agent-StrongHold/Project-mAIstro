"""Design Studio time-travel over the canonical durable spine (#1615, M7-A16).

The product surface for "inspect and fork a loop at event sequence N": a
lineage timeline keyed by the Run's durable event sequence, an inspect-only
view at one position, and a fork that creates a child Run with a reason.
Every operation delegates to the #1612 runtime contract
(``CanonicalDurableRunStore.state_timeline`` / ``load_state`` /
``fork_from_state``); nothing here re-implements traversal history, keeps a
second snapshot store, or starts work. A fork admits a QUEUED child and
stops -- new effects begin only when the child is explicitly resumed through
the ordinary durable executor under the canonical Attempt firewall.

Authorization is the same two-door shape the cancel control uses (#1174,
#1152, #2466):

* reads (timeline, inspection) resolve the Run through the shared inspection
  seam first, so a Run outside the caller's Workspace universe is
  indistinguishable from one that does not exist — and the projection row's
  canonical link is then attributed before the durable spine is opened:
  ``detail["canonical_run_id"]`` alone is not read authorization (the
  invariant routes/eval_judge.py states for the verdict overlay), so the
  spine is read only when the scoped reader admits the caller to the Run
  itself and the Run is filed in the row's own Workspace;
* the fork is a lifecycle mutation: read visibility never admits it. The
  target resolves through the shared ``RunStoreBoundary.require_run_mutation``
  gate -- the Run's initiating principal or a Workspace administrator -- and a
  projection row filed in one Workspace cannot delegate mutation of a
  canonical Run filed in another.

Without a wired canonical bridge there is no durable timeline to read and no
fork to admit: the service answers ``TimeTravelSpineUnavailable`` (the route
serves 503) rather than fabricating positions from the projection, which holds
no Graph state history at all.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from maistro.graph.durable_runs.stores import fence_decisions_of
from maistro.graph.durable_runs.time_travel import (
    UnknownGraphRunError,
)
from maistro.graph.execution_state import thaw_json_value
from maistro.runs.goal_context import GOAL_ID_KEY, GOAL_REVISION_KEY
from maistro.runs.model import DURABLE_GRAPH_FORK_PROVENANCE
from services.dag_run_inspection import visible_run_detail

#: Blackboard namespace holding one durable record per produced artifact
#: (maistro_design.creative_nodes). Inspection relays the records verbatim as
#: artifact refs; it never rebuilds an artifact from caller memory.
_ARTIFACT_REF_PREFIX = "artifact::"


class TimeTravelSpineUnavailable(RuntimeError):
    """No canonical durable bridge is wired; time-travel cannot answer."""


def _bridge() -> tuple[Any, Any, Any]:
    """(engine, durable graph store, scoped reader) or a fail-closed refusal."""
    from services.engine import get_engine

    try:
        engine = get_engine()
    except RuntimeError:
        raise TimeTravelSpineUnavailable("canonical execution spine unavailable") from None
    store = getattr(engine, "graph_run_store", None)
    if store is None or not hasattr(store, "state_timeline"):
        raise TimeTravelSpineUnavailable("canonical execution spine unavailable")
    return engine, store, getattr(engine, "run_reader", None)


def _canonical_run_id(detail: dict[str, Any], run_id: str) -> str:
    return str(detail.get("canonical_run_id") or run_id)


async def _attributed_canonical_run(
    engine: Any, reader: Any, uid: str, detail: dict[str, Any], canonical_id: str
) -> Any | None:
    """The canonical Run behind ``detail``, only when the row may name it.

    A projection row is visible to its own Workspace's members, but its
    ``canonical_run_id`` is data, not authority: the overlay deliberately
    leaves a row unchanged when its canonical Run is unreadable or filed in
    another Workspace, so the id can name a foreign Run whose durable history
    must never surface here. The attribution is the read-side twin of the
    fork's mutation-gate check: the scoped reader admits this caller to the
    Run itself and the Run is filed in the detail's own Workspace. Without a
    wired reader the embedded Run store stands in (the degraded mode the fork
    also serves), with the same attribution requirement; when neither can
    resolve the Run, nothing can be attributed and nothing is served. Every
    refusal degrades to the seam's non-disclosing answer, so nothing about a
    foreign Run is confirmed.
    """
    run: Any = None
    if reader is not None:
        try:
            run = await reader.get_run(canonical_id, principal_id=uid)
        except Exception:
            return None
    else:
        run_store = getattr(engine, "run_store", None)
        if run_store is None:
            return None
        try:
            run = await run_store.get_run(canonical_id)
        except Exception:
            return None
    if run is None:
        return None
    if run.workspace_id != str(detail.get("workspace_id") or ""):
        return None
    return run


def _fence_decisions(record: Any) -> list[dict[str, Any]]:
    """First-class fence rows from the append-only decision ledger.

    ``metadata["fence_decisions"]`` is the durable record of what a person
    decided at a waiting NodeRun (#794): ``park_record()`` writes only this
    ledger -- never ``hitl_answers``, which additionally keeps just one
    answer per node -- so projecting the ledger is the only projection that
    includes parks and preserves every settlement in order.
    ``fence_decisions_of()`` re-validates each entry (#774/#775), so a
    malformed or foreign row fails closed instead of surfacing as an
    invented decision; rows come back oldest first, in ledger order.
    """
    if record is None:
        return []
    metadata = getattr(getattr(record, "graph_state", None), "metadata", None)
    if not isinstance(metadata, Mapping):
        return []
    return [
        {
            "fence_decision_id": decision.fence_decision_id,
            "node_id": decision.node_id,
            "decision": decision.decision.value,
            "redirect_target": (
                decision.redirect_target.value if decision.redirect_target else None
            ),
            "answered_at": decision.decided_at.isoformat(),
            "rubric_id": decision.rubric_id,
            "rubric_revision": decision.rubric_revision,
            "reason": decision.rationale,
            "decided_by": decision.decided_by,
            "source": "fence_decisions",
        }
        for decision in fence_decisions_of(record)
    ]


def _fork_fact(provenance: Any) -> dict[str, Any] | None:
    """The #1612 fork provenance a child Run carries, when it is a fork."""
    if not isinstance(provenance, Mapping):
        return None
    fact = provenance.get(DURABLE_GRAPH_FORK_PROVENANCE)
    return dict(fact) if isinstance(fact, Mapping) else None


def _epoch_row(epoch: Any) -> dict[str, Any]:
    return {
        "sequence": epoch.sequence,
        "state_hash": epoch.state_hash,
        "graph_snapshot_hash": epoch.graph_snapshot_hash,
        "recorded_at": epoch.recorded_at.isoformat() if epoch.recorded_at else None,
        "commit_sequence": epoch.commit_sequence,
        "checkpoint_sequence": epoch.checkpoint_sequence,
    }


async def time_travel_timeline(uid: str, run_id: str) -> dict[str, Any] | None:
    """The lineage timeline keyed by event sequence, or None when not visible.

    Observation only. A visible Run with no durable Graph continuation gets
    an honest empty timeline with its cause -- the caller may already inspect
    the Run, so the absence of a Graph history is discloseable, unlike the
    Run's existence itself.
    """
    detail = await visible_run_detail(uid, run_id)
    if detail is None:
        return None
    engine, store, reader = _bridge()
    canonical_id = _canonical_run_id(detail, run_id)
    if await _attributed_canonical_run(engine, reader, uid, detail, canonical_id) is None:
        return None
    try:
        timeline = await store.state_timeline(canonical_id)
    except UnknownGraphRunError:
        return {
            "run_id": run_id,
            "canonical_run_id": canonical_id,
            "sequences": [],
            "latest_sequence": 0,
            "fence_decisions": [],
            "fork": None,
            "cause": "no durable Graph continuation recorded for this Run",
        }
    record = await store.get(canonical_id)
    provenance = record.run.provenance if record is not None else None
    return {
        "run_id": run_id,
        "canonical_run_id": canonical_id,
        "sequences": [_epoch_row(epoch) for epoch in timeline],
        "latest_sequence": timeline[-1].sequence if timeline else 0,
        "fence_decisions": _fence_decisions(record),
        "fork": _fork_fact(provenance),
    }


def _artifact_refs(blackboard: Any) -> list[dict[str, Any]]:
    """The durable artifact records the state's blackboard holds, verbatim."""
    if not isinstance(blackboard, Mapping):
        return []
    refs: list[dict[str, Any]] = []
    for key in sorted(blackboard):
        if not isinstance(key, str) or not key.startswith(_ARTIFACT_REF_PREFIX):
            continue
        record = blackboard[key]
        refs.append(
            {
                "key": key,
                "artifact_id": record.get("artifact_id") if isinstance(record, Mapping) else None,
                # Plain JSON containers: the frozen state holds tuples/proxies,
                # the projection serves the same shapes HTTP serializes.
                "record": thaw_json_value(record),
            }
        )
    return refs


def _score_row(score: Any) -> dict[str, Any]:
    return {
        "eval_id": score.eval_id,
        "node_run_id": score.node_run_id,
        "attempt_id": score.attempt_id,
        "goal_id": score.goal_id,
        "goal_revision": score.goal_revision,
        "rubric_id": score.rubric_id,
        "rubric_revision": score.rubric_revision,
        "dimension_id": score.dimension_id,
        "raw_score": score.raw_score,
        "passed": score.passed,
        "method": score.method.value,
        "evidence_pointers": list(score.evidence_pointers),
        "scored_at": score.scored_at.isoformat(),
    }


def _goal_binding(detail: dict[str, Any], run: Any) -> dict[str, Any] | None:
    """The Goal revision the Run was admitted under, as recorded.

    The inspection seam's ``goal_context`` wins when it is disclosed. Its
    canonical reader (``goal_context_of``) fails closed on a non-string
    revision, and the #795 proof records its revision as an int -- so when
    the seam discloses nothing, this relays the same canonical provenance
    keys verbatim (``maistro.runs.goal_context``'s one spelling), stringifying
    the recorded revision for display. A revision that was never recorded
    stays absent: nothing is guessed here.
    """
    disclosed = detail.get("goal_context")
    if isinstance(disclosed, Mapping) and disclosed.get("goal_id"):
        return dict(disclosed)
    provenance = getattr(run, "provenance", None)
    if isinstance(provenance, Mapping):
        goal_id = provenance.get(GOAL_ID_KEY)
        revision = provenance.get(GOAL_REVISION_KEY)
        if (
            isinstance(goal_id, str)
            and goal_id.strip()
            and revision is not None
            and str(revision).strip()
        ):
            return {"goal_id": goal_id, "goal_revision": str(revision)}
    return None


async def time_travel_inspection(uid: str, run_id: str, sequence: int) -> dict[str, Any] | None:
    """Inspect-only view at event position ``sequence``; None when not visible.

    Projects only what the durable record holds at that position: the loaded
    state's Goal/Rubric evidence, the eval-on-Run score rows recorded at or
    before the epoch (append-only Run evidence, never a sidecar), the
    blackboard's artifact refs, and the fence decisions the state carries.
    The #1612 load re-verifies content and linkage, so pruned or tampered
    evidence fails closed here instead of reconstructing a state nobody
    persisted.
    """
    detail = await visible_run_detail(uid, run_id)
    if detail is None:
        return None
    engine, store, reader = _bridge()
    canonical_id = _canonical_run_id(detail, run_id)
    run = await _attributed_canonical_run(engine, reader, uid, detail, canonical_id)
    if run is None:
        return None
    load = await store.load_state(canonical_id, sequence)
    epoch = load.events[-1]

    run_store = getattr(engine, "run_store", None)
    # The attribution above is the read authorization for these append-only
    # evidence rows; the store has no scoped score reader to delegate to.
    scores = await run_store.list_eval_scores(canonical_id) if run_store is not None else []
    as_of = [score for score in scores if score.scored_at <= epoch.recorded_at]
    latest = max(as_of, key=lambda item: (item.scored_at, item.eval_id)) if as_of else None
    return {
        "run_id": run_id,
        "canonical_run_id": canonical_id,
        "sequence": load.sequence,
        "state_hash": load.state_hash,
        "graph_snapshot_hash": load.graph_snapshot_hash,
        "recorded_at": epoch.recorded_at.isoformat() if epoch.recorded_at else None,
        "event_count": len(load.events),
        "goal_context": _goal_binding(detail, run),
        "eval_identity": (
            {
                "goal_id": latest.goal_id,
                "goal_revision": latest.goal_revision,
                "rubric_id": latest.rubric_id,
                "rubric_revision": latest.rubric_revision,
            }
            if latest is not None
            else None
        ),
        "scores": [_score_row(score) for score in as_of],
        "artifact_refs": _artifact_refs(load.graph_state.blackboard_snapshot),
        "fence_decisions": _fence_decisions(load),
        "traversal_commit_sequences": [c.commit_sequence for c in load.traversal_commits],
        "traversal_checkpoint_sequences": [
            c.checkpoint_sequence for c in load.traversal_checkpoints
        ],
        "fork": _fork_fact(run.provenance if run is not None else None),
    }


async def fork_at_sequence(
    uid: str, run_id: str, sequence: int, reason: str
) -> dict[str, Any] | None:
    """Fork a child Run at ``sequence`` through #1612; None when not visible.

    The mutation gate mirrors the cancel control exactly: the wired reader
    triple when one exists, the embedded Workspace authority otherwise, and
    the projection-to-Run Workspace attribution check on top. The fork itself
    is ``fork_from_state`` -- a QUEUED child with the fork fact in its
    provenance, the source Run never written, no work started.
    """
    detail = await visible_run_detail(uid, run_id)
    if detail is None:
        return None
    engine, store, reader = _bridge()
    canonical_id = _canonical_run_id(detail, run_id)

    from maistro.runs.scoped_reads import RunNotVisible
    from maistro.runs.store_boundary import RunStoreBoundary
    from services.workspace_authority import EmbeddedRuntimeUnavailable, canonical_workspace_store

    run_store = getattr(engine, "run_store", None)
    if run_store is None:
        raise TimeTravelSpineUnavailable("canonical execution spine unavailable")
    try:
        if reader is None:
            workspace_store = await canonical_workspace_store()
            boundary = RunStoreBoundary(run_store, workspace_store, workspace_store.project_store)
        else:
            boundary = RunStoreBoundary(
                reader.run_store, reader.workspace_store, reader.project_store
            )
        run = await boundary.require_run_mutation(canonical_id, principal_id=uid)
    except RunNotVisible:
        # Absent, foreign, and initiator/admin-refused targets share the read
        # seam's one non-disclosing answer (#1152).
        return None
    except EmbeddedRuntimeUnavailable as exc:
        raise TimeTravelSpineUnavailable("canonical execution spine unavailable") from exc
    if run.workspace_id != str(detail.get("workspace_id") or ""):
        return None

    child = await store.fork_from_state(canonical_id, sequence, reason, actor_principal_id=uid)
    fact = _fork_fact(child.run.provenance) or {}
    return {
        "child_run_id": child.run.run_id,
        "parent_run_id": canonical_id,
        "status": child.run.status.value,
        "source_event_sequence": fact.get("source_event_sequence", sequence),
        "source_state_hash": fact.get("source_state_hash"),
        "reason": reason,
        "fork_provenance": fact,
    }
