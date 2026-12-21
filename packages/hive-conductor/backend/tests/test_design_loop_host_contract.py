"""The Design Studio loop host projects canonical evidence only (#986, M7-A10).

The loop host chrome — spine, Rubric panel, wave list, scoreboard, fence bar,
lineage, and pack viewers — must be a projection of canonical APIs: the shared
inspection seam (`/v1/dag-runs/{run_id}`), the waiting-NodeRun door
(`/v1/hitl`), and the pack listing (`/v1/design/packs`). This is the contract
test for the #986 invariants. It fails when:

- a client timer drives pipeline stages (#286/#465: no setTimeout/setInterval
  stage animation presented as progress — a phase moves only when new
  canonical evidence is read);
- the derivation module stops being pure evidence projection (an HTTP client
  in lib/designLoopHost would let a panel render from something that is not
  the inspection seam's answer);
- a fence verb is wired anywhere except the #794 waiting-NodeRun answer path
  (park/redirect/accept without waiting NodeRun evidence must be impossible
  from the UI, so the only fence mutation the page may call is
  POST /v1/hitl/{run_id}/{node_id}/answer);
- the pack viewers stop failing closed (an unknown artifact kind must render
  an explicit refusal, never a blank canvas).

Like `test_design_loop_start_contract.py`, the scan is static source with
comments stripped: the failure it guards is a code shape, and prose may
explain what the code may not do.
"""

from __future__ import annotations

import re
from pathlib import Path

_PACKAGES = Path(__file__).resolve().parents[3]
_FRONTEND_SRC = _PACKAGES / "hive-conductor/frontend/src"
_HOST_MODULE = _FRONTEND_SRC / "packages/canvas/lib/designLoopHost.ts"
_HOST_PAGE = _FRONTEND_SRC / "packages/canvas/DesignStudio.tsx"

#: The closed loop spine (ADR-092926-7a01): exactly these phases, no private
#: stage vocabulary and no client-invented phase.
SPINE_PHASES = ("rubric", "explore", "execute", "evaluate", "refine", "accepted", "parked")

TIMER_RE = re.compile(r"\b(?:setTimeout|setInterval)\s*\(")
SPINE_PHASES_DECL_RE = re.compile(
    r"export const SPINE_PHASES\s*=\s*\[([^\]]+)\]\s*as const",
    re.DOTALL,
)
STRING_RE = re.compile(r'"([^"]+)"')
EXPORT_FN_RE = re.compile(r"export function (\w+)")
_API_CALL_RE = re.compile(r"""api(Get|Post|Put|Patch|Delete)<[^>]*>\(\s*[`'"]([^`'"]+)""")
_FETCH_RE = re.compile(r"\bfetch\s*\(")
_FAIL_CLOSED_RE = re.compile(r"fail[s]? closed", re.IGNORECASE)
_CANVAS_REFUSAL_RE = re.compile(r"blank canvas", re.IGNORECASE)


def _strip_ts_comments(text: str) -> str:
    """Remove TS/TSX comments so documented prohibitions never self-trip."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.DOTALL)
    return re.sub(r"(?<!:)//[^\n]*", "", text)


def test_host_module_files_exist() -> None:
    assert _HOST_MODULE.is_file(), (
        "lib/designLoopHost.ts went missing; the loop host has no derivation seam"
    )
    assert _HOST_PAGE.is_file(), "DesignStudio.tsx went missing; there is no loop host page"


def test_no_client_timer_drives_pipeline_stages() -> None:
    offenders: list[str] = []
    for path in (_HOST_MODULE, _HOST_PAGE):
        if TIMER_RE.search(_strip_ts_comments(path.read_text(encoding="utf-8"))):
            offenders.append(str(path.relative_to(_PACKAGES)))
    assert not offenders, (
        "A client timer appeared in the loop host; phases move only when new "
        "canonical evidence is read, never on a clock (#286/#465, #986): "
        f"{offenders}"
    )


def test_spine_is_the_closed_adr_phase_set() -> None:
    source = _strip_ts_comments(_HOST_MODULE.read_text(encoding="utf-8"))
    match = SPINE_PHASES_DECL_RE.search(source)
    assert match, (
        "SPINE_PHASES is not declared as the closed const set; the spine grew a private stage list"
    )
    declared = tuple(STRING_RE.findall(match.group(1)))
    assert declared == SPINE_PHASES, (
        f"spine phases drifted off the ADR-092926-7a01 set: declared={declared}"
    )


def test_host_module_is_pure_derivation_and_exports_the_projection_seam() -> None:
    source = _strip_ts_comments(_HOST_MODULE.read_text(encoding="utf-8"))
    assert not _FETCH_RE.search(source), (
        "lib/designLoopHost.ts fetches; it is the evidence-projection seam, "
        "and an HTTP client there would let a panel render from anything but "
        "the canonical answers the page already read (#986)"
    )
    for fn in (
        "deriveSpine",
        "deriveRubricPanel",
        "deriveWaves",
        "deriveScoreboard",
        "deriveFenceBar",
        "deriveLineage",
        "packArtifactView",
        "fenceForRun",
        "extractJudgedArtifact",
    ):
        assert EXPORT_FN_RE.search(source) and re.search(rf"export function {fn}\b", source), (
            f"derive seam lost export function {fn}; the page would have to "
            "re-derive loop state locally"
        )


def test_fence_verbs_settle_only_through_the_hitl_answer_path() -> None:
    """Every mutating call in the loop host page is a canonical route, and the
    only fence mutation is the #794 waiting-NodeRun answer."""
    page_source = _strip_ts_comments(_HOST_PAGE.read_text(encoding="utf-8"))
    module_source = _strip_ts_comments(_HOST_MODULE.read_text(encoding="utf-8"))
    # The derivation module performs no writes at all.
    assert not re.search(r"apiPost|apiPut|apiPatch|apiDelete", module_source), (
        "lib/designLoopHost.ts mutates; fence verbs settle only through the page's #794 answer call"
    )
    calls = _API_CALL_RE.findall(page_source)
    # Loop-mint posts are the #988 chrome (not this lane); everything else the
    # page posts must be a mounted canonical route, and the only fence write
    # is the HITL answer on a waiting NodeRun. The pending read is a GET and
    # never settles anything.
    fence_writes = [
        path
        for method, path in calls
        if method in {"Post", "Put", "Patch", "Delete"} and "/hitl/" in path
    ]
    assert fence_writes == [
        "/v1/hitl/${encodeURIComponent(fence.run_id)}/${encodeURIComponent(fence.node_id)}/answer"
    ], f"the fence bar writes somewhere other than the #794 answer path: {fence_writes}"
    # The answer call is guarded by a fence payload built from disclosed
    # evidence — fenceAnswerPayload refuses without the proposal, the cited
    # re-evaluation Attempt, and (over a failing gate) the rationale.
    module_source_must_guard = "export function fenceAnswerPayload"
    assert module_source_must_guard in module_source, "fenceAnswerPayload went missing"
    assert "if (!reEvalAttemptId) return null;" in module_source, (
        "fenceAnswerPayload no longer refuses an accept without a cited "
        "re-evaluation Attempt; that citation is what makes a UI-only click "
        "impossible on this path (#794)"
    )
    assert "failedDimensions.length > 0 && !reason" in module_source, (
        "fenceAnswerPayload no longer requires recorded rationale when the "
        "accept overrides a failing gate"
    )


def test_pack_viewers_fail_closed() -> None:
    source = _strip_ts_comments(_HOST_MODULE.read_text(encoding="utf-8"))
    assert _FAIL_CLOSED_RE.search(source) and _CANVAS_REFUSAL_RE.search(source), (
        "packArtifactView lost its fail-closed refusal wording; unknown "
        "artifact kinds must render an explicit refusal, never a blank canvas (#986)"
    )
    # The page routes both refusal kinds to the same alert element.
    page_source = _strip_ts_comments(_HOST_PAGE.read_text(encoding="utf-8"))
    assert 'data-testid="pack-viewer-fail-closed"' in page_source, (
        "the loop host page lost the fail-closed pack viewer element"
    )


def test_panels_render_only_with_run_evidence() -> None:
    page_source = _strip_ts_comments(_HOST_PAGE.read_text(encoding="utf-8"))
    assert 'evidenceStatus === "ready" && evidence && spine &&' in page_source, (
        "the loop host panels are no longer gated on ready Run evidence; "
        "chrome without Run evidence is exactly what #986 forbids"
    )
    assert 'data-testid="loop-host-unavailable"' in page_source, (
        "the loop host lost its explicit unavailable state"
    )
