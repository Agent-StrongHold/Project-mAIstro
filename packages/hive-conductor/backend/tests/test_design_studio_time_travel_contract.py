"""The Design Studio time-travel surface stays a canonical projection (#1615).

The time-travel chrome — the event-sequence timeline, the inspect-at-N view,
and the fork control — must obey the same invariants as the #986 loop host:

- the derivation module (`lib/designLoopHost.ts`) stays pure evidence
  projection: it parses and derives the canonical time-travel answers and
  performs no HTTP and no writes;
- the only fork mutation is `POST /v1/dag-runs/{id}/time-travel/{n}/fork`
  (the #1612 child-Run fork); there is no client-side snapshot store and no
  second fork path;
- loop state is never persisted in the browser: the loop host component and
  the derivation module contain no localStorage/sessionStorage/indexedDB;
- the timeline is keyed by the server's event sequences, and fence decisions
  render as first-class rows, not chat bubbles;
- a fork without a non-blank reason is impossible from the UI, and inspection
  is a read (GET), never a mutation;
- an inspection answer for a sequence the reviewer has already stepped away
  from is discarded: the inspect-at-N read is an event-handler flow with no
  effect cleanup to lean on, so `stepTo` carries its own supersession guard
  ahead of every settlement (ready, malformed, failed).

Like `test_design_loop_host_contract.py`, the scan is static source with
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

_STORAGE_RE = re.compile(r"\b(?:localStorage|sessionStorage|indexedDB)\b")
_API_CALL_RE = re.compile(r"""api(Get|Post|Put|Patch|Delete)<[^>]*>\(\s*[`'"]([^`'"]+)""")
_FETCH_RE = re.compile(r"\bfetch\s*\(")


def _strip_ts_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.DOTALL)
    return re.sub(r"(?<!:)//[^\n]*", "", text)


def _module_source() -> str:
    return _strip_ts_comments(_HOST_MODULE.read_text(encoding="utf-8"))


def _page_source() -> str:
    return _strip_ts_comments(_HOST_PAGE.read_text(encoding="utf-8"))


def _loop_host_component_source() -> str:
    """The DesignLoopHost component body — where loop state would be kept."""
    source = _page_source()
    index = source.find("function DesignLoopHost(")
    assert index >= 0, "DesignLoopHost went missing; there is no loop host component"
    return source[index:]


def _step_to_source(page: str) -> str:
    """The `stepTo` handler — the inspect-at-N read every seq button fires.

    The handler is a two-space-indented member of the component, so its body
    runs from its signature to the first line that closes at that indent.
    """
    index = page.find("async function stepTo(")
    assert index >= 0, "stepTo went missing; the timeline could no longer inspect a sequence"
    end = page.find("\n  }\n", index)
    assert end > index, "stepTo has no closing brace at the component member indent"
    return page[index:end]


_SUPERSESSION_GUARD_RE = re.compile(r"if \(ttRequestedRef\.current !== sequence\) return;")
_SETTLEMENT_RE = re.compile(r'setTtInspectStatus\("(?:ready|unavailable)"\)')


def _unguarded_settlements(step_to: str) -> list[int]:
    """Offsets of the inspections installs no supersession check precedes."""
    guards = [match.start() for match in _SUPERSESSION_GUARD_RE.finditer(step_to)]
    return [
        match.start()
        for match in _SETTLEMENT_RE.finditer(step_to)
        if not any(guard < match.start() for guard in guards)
    ]


def test_time_travel_derivation_seam_exists_and_is_pure() -> None:
    source = _module_source()
    for fn in (
        "parseTimeTravelTimeline",
        "parseTimeTravelInspection",
        "deriveTimeTravelRows",
        "forkReasonPayload",
    ):
        assert re.search(rf"export function {fn}\b", source), (
            f"derive seam lost export function {fn}; the page would have to "
            "re-derive time-travel state locally (#1615)"
        )
    assert not _FETCH_RE.search(source), (
        "lib/designLoopHost.ts fetches; the time-travel derivations must stay "
        "pure projections of the canonical answers the page already read"
    )
    assert not re.search(r"apiPost|apiPut|apiPatch|apiDelete", source), (
        "lib/designLoopHost.ts mutates; the only time-travel write is the "
        "page's canonical fork call"
    )


def test_fork_writes_only_the_canonical_time_travel_route() -> None:
    calls = _API_CALL_RE.findall(_page_source())
    fork_writes = [
        (method, path)
        for method, path in calls
        if method in {"Post", "Put", "Patch", "Delete"} and "time-travel" in path
    ]
    assert fork_writes == [
        ("Post", "/v1/dag-runs/${encodeURIComponent(runId)}/time-travel/${ttSelected}/fork")
    ], (
        "the fork control writes somewhere other than the #1612 canonical "
        f"fork route (a second fork path or a snapshot upload): {fork_writes}"
    )
    # The timeline and inspection reads are GETs on the same canonical seam.
    reads = [path for method, path in calls if method == "Get" and "time-travel" in path]
    assert "/v1/dag-runs/${encodeURIComponent(runId)}/time-travel" in reads
    assert "/v1/dag-runs/${encodeURIComponent(runId)}/time-travel/${sequence}" in reads


def test_no_browser_snapshot_store_for_loop_state() -> None:
    assert not _STORAGE_RE.search(_module_source()), (
        "the derivation module persists loop state in the browser; the "
        "browser must never become a snapshot store (#1615 stop condition)"
    )
    assert not _STORAGE_RE.search(_loop_host_component_source()), (
        "the loop host component persists loop state in the browser; every "
        "position must be re-read from the canonical API (#1615)"
    )


def test_timeline_is_keyed_by_server_event_sequence() -> None:
    page = _page_source()
    assert 'data-testid="tt-timeline"' in page, "the time-travel timeline element went missing"
    assert "data-sequence={row.sequence}" in page, (
        "timeline rows are no longer keyed by the server's event sequence; "
        "a client-invented position index would let the UI name a state "
        "nobody persisted"
    )
    assert "onClick={() => void stepTo(row.sequence)}" in page, (
        "stepping no longer targets the disclosed sequence"
    )
    module = _module_source()
    assert ".sort((a, b) => a.sequence - b.sequence)" in module, (
        "deriveTimeTravelRows no longer orders epochs by their recorded sequence"
    )


def test_fence_decisions_are_first_class_rows() -> None:
    page = _page_source()
    assert 'data-testid="tt-fence-row"' in page, (
        "fence decisions lost their first-class timeline row; they must not "
        "degrade into chat bubbles (#1615)"
    )
    assert "data-fence-decision={row.decision.decision}" in page
    module = _module_source()
    assert 'kind: "fence"' in module and 'kind: "epoch"' in module, (
        "the timeline row union lost its fence/epoch kinds"
    )
    assert "value.fence_decisions" in module, (
        "fence rows are no longer parsed from the server's disclosed decisions"
    )


def test_fork_requires_reason_and_inspection_is_read_only() -> None:
    module = _module_source()
    assert "if (!trimmed) return null;" in module, (
        "forkReasonPayload no longer refuses a blank reason; the reason is "
        "the durable answer to why a variant exists, not optional chrome"
    )
    page = _page_source()
    assert "disabled={ttSelected === null || forkBusy || !forkReasonPayload(forkReason)}" in page, (
        "the fork button is no longer disabled without a selected sequence and a non-blank reason"
    )
    assert 'data-testid="tt-inspection"' in page
    assert "Inspect at sequence {ttSelected} (inspect-only)" in page, (
        "the inspection view lost its inspect-only disclosure"
    )


def test_superseded_inspection_answer_is_discarded() -> None:
    """A late answer for an earlier sequence must never install over a newer one.

    Every `seq N` button stays enabled while an answer is pending, the panel
    header renders the *selected* sequence, and the fork acts on that same
    selection — so without a guard, a slow read for sequence 2 landing after
    sequence 5 was selected would label sequence 2's state as "sequence 5" and
    leave the fork aimed at 5 while the reviewer reads 2's evidence. The
    component's effect-driven reads already lean on their `cancelled` cleanup;
    `stepTo` is an event-handler flow and has none, so it records the requested
    sequence in a ref and refuses to settle once that ref has moved on.
    """
    host = _loop_host_component_source()
    assert "const ttRequestedRef = useRef<number | null>(null);" in host, (
        "the loop host no longer keeps the sequence the latest inspection click "
        "asked for; stepTo cannot tell a superseded answer from the current one"
    )
    step_to = _step_to_source(_page_source())
    assert "ttRequestedRef.current = sequence;" in step_to, (
        "stepTo no longer records the sequence it was asked for before reading"
    )
    read = step_to.find("/time-travel/${sequence}`)")
    assert read >= 0, "stepTo no longer reads the canonical #1612 inspect-at-N route"
    settlements = _SETTLEMENT_RE.findall(step_to)
    assert len(settlements) == 3, (
        f"expected stepTo to settle exactly three ways (ready, malformed, failed); "
        f"found {settlements} — re-read the handler before trusting this scan"
    )
    unguarded = _unguarded_settlements(step_to)
    assert unguarded == [], (
        "stepTo installs an inspection answer without first checking that the "
        f"sequence is still the requested one (offsets {unguarded}); a slower, "
        "earlier answer would overwrite the newer selection's evidence (#1615)"
    )
    # Negative control: the same scan refuses the handler with the guards
    # stripped, so the assertion above is a detector, not a tautology.
    stripped = step_to.replace("if (ttRequestedRef.current !== sequence) return;", "")
    assert stripped != step_to, "the supersession guard text drifted; update the scan with it"
    assert len(_unguarded_settlements(stripped)) == 3, (
        "the scan no longer notices a missing supersession guard"
    )
