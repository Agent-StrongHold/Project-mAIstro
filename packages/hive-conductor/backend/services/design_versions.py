"""Make on the versioned artifact model (SPEC-092826-a780, make-versions slice).

`maistro_design.versions.CreativeArtifactService` already owns append-only
versions, human/agent origin, draft/accepted/rejected review state and locks.
This module is the Conductor's thin adapter over it for the two structured
editors (DeckBuilder and the fixed-page editor):

* a typed, addressable document shape per editor, so every slide and layer has
  a stable address (``slides.<id>`` / ``layers.<id>``) that diffs and region
  locks can name;
* the existing Design scan path (`maistro_design.scan.scan_design_text`) on
  every text leaf before anything is written — fail-closed, never "cleaned";
* a Workspace binding for each lineage. Design projects are org-scoped
  (#326); a lineage additionally belongs to exactly one Workspace, recorded
  here, and every read or write is authorized against that Workspace;
* verification of an agent refinement against the canonical Run it names, so
  agent origin is never a client claim.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import stores
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from maistro_design.scan import scan_design_text
from maistro_design.version_store import PgArtifactVersionStore
from maistro_design.versions import ArtifactVersion, CreativeArtifactService
from services.model_store import JsonStore

EditorKind = Literal["deck", "fixed_page"]

#: Lineage -> Workspace binding. Service-owned, registered with the central
#: persistence wiring like every other durable product store (#1046).
lineage_store: JsonStore = stores.register_json_store(JsonStore("design_artifact_lineages"))

_ID = r"[A-Za-z0-9_-]{1,64}"
SlideAddress = Annotated[str, Field(pattern=rf"^slides\.{_ID}$")]
LayerAddress = Annotated[str, Field(pattern=rf"^layers\.{_ID}$")]
_COLOR = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{3,8}$")]
_COORD = Annotated[float, Field(ge=0, le=10_000)]

MAX_SLIDES = 200
MAX_LAYERS = 200


class DocumentRejected(ValueError):
    """Content failed validation or the Design scan; nothing was written."""

    def __init__(self, detail: str, *, flags: tuple[str, ...] = ()) -> None:
        super().__init__(detail)
        self.flags = flags


class DeckSlide(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: SlideAddress
    html: str = Field(default="", max_length=200_000)
    notes: str = Field(default="", max_length=20_000)


class DeckDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["deck"] = "deck"
    title: str = Field(default="", max_length=300)
    slides: list[DeckSlide] = Field(min_length=1, max_length=MAX_SLIDES)

    @model_validator(mode="after")
    def _unique_addresses(self) -> DeckDocument:
        _require_unique([slide.address for slide in self.slides])
        return self


class PageLayer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: LayerAddress
    name: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=20_000)
    x: _COORD = 0
    y: _COORD = 0
    width: _COORD = 0
    height: _COORD = 0
    color: _COLOR = "#000000"
    background: _COLOR = "#ffffff"


class FixedPageDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["fixed_page"] = "fixed_page"
    title: str = Field(default="", max_length=300)
    layers: list[PageLayer] = Field(min_length=1, max_length=MAX_LAYERS)

    @model_validator(mode="after")
    def _unique_addresses(self) -> FixedPageDocument:
        _require_unique([layer.address for layer in self.layers])
        return self


Document = DeckDocument | FixedPageDocument


def _require_unique(addresses: list[str]) -> None:
    if len(set(addresses)) != len(addresses):
        raise ValueError("addresses must be unique within a document")


# ─── document parsing, scanning, serialization ───────────────────────────────


def parse_document(editor: EditorKind, raw: Any) -> Document:
    """Validate a client or stored document for `editor`; never coerce kinds."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DocumentRejected("content is not a JSON document") from exc
    if not isinstance(raw, dict):
        raise DocumentRejected("content must be a JSON object")
    model = DeckDocument if editor == "deck" else FixedPageDocument
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        raise DocumentRejected(
            f"content is not a valid {editor} document: {exc.error_count()} error(s)"
        ) from None


def scan_document(document: Document) -> None:
    """Run every text leaf through the existing Design output scan.

    Slide markup is a browser markup sink, so the visual-artifact families run
    there; notes, names and layer text are rendered as text and take the
    unconditional families only. Any blocking flag refuses the whole write.
    """
    leaves: list[tuple[str, str, bool]] = [("title", document.title, False)]
    if isinstance(document, DeckDocument):
        for slide in document.slides:
            leaves.append((f"{slide.address}.html", slide.html, True))
            leaves.append((f"{slide.address}.notes", slide.notes, False))
    else:
        for layer in document.layers:
            leaves.append((f"{layer.address}.name", layer.name, False))
            leaves.append((f"{layer.address}.text", layer.text, False))
    flags: list[str] = []
    for label, value, markup in leaves:
        if not value:
            continue
        report = scan_design_text(value, label=label, visual_artifact=markup)
        flags.extend(report.blocking_flags)
    if flags:
        raise DocumentRejected("content failed the Design output scan", flags=tuple(flags))


def serialize(document: Document) -> str:
    return document.model_dump_json()


def checked_content(editor: EditorKind, raw: Any) -> tuple[Document, str]:
    """Parse + scan + canonical-serialize: the one gate every write passes."""
    document = parse_document(editor, raw)
    scan_document(document)
    return document, serialize(document)


def _items(document: Document) -> list[Any]:
    return list(document.slides) if isinstance(document, DeckDocument) else list(document.layers)


def diff_documents(before: Document | None, after: Document) -> list[dict[str, Any]]:
    """Address-level diff: one row per slide/layer, in `after` order, then removals."""
    old = {item.address: item for item in _items(before)} if before is not None else {}
    rows: list[dict[str, Any]] = []
    for item in _items(after):
        address = item.address
        prior = old.pop(address, None)
        if prior is None:
            change = "added"
        elif prior.model_dump() == item.model_dump():
            change = "unchanged"
        else:
            change = "modified"
        rows.append(
            {
                "address": address,
                "change": change,
                "before": prior.model_dump() if prior is not None else None,
                "after": item.model_dump(),
            }
        )
    for address, prior in old.items():
        rows.append(
            {"address": address, "change": "removed", "before": prior.model_dump(), "after": None}
        )
    return rows


def changed_addresses(before: Document | None, after: Document) -> tuple[str, ...]:
    return tuple(
        row["address"] for row in diff_documents(before, after) if row["change"] != "unchanged"
    )


# ─── agent replies ────────────────────────────────────────────────────────────

_SLIDE_BLOCK = re.compile(r'<slide(?:\s+index="(\d+)")?>([\s\S]*?)</slide>', re.IGNORECASE)


def apply_agent_reply(
    parent: DeckDocument, reply: str, *, selected_address: str | None = None
) -> DeckDocument:
    """The deck an agent reply proposes, built server-side from the parent.

    The same `<slide index="N">…</slide>` grammar the editor used to apply
    in the browser. An indexed block replaces that slide; the first unindexed
    block replaces the selected slide when a selection rode with the request;
    any other block is a new slide with a fresh address. Nothing is applied
    here — the result is recorded as a draft for the person to review.
    """
    slides = [slide.model_copy() for slide in parent.slides]
    positions = {slide.address: index for index, slide in enumerate(slides)}
    selection_used = False
    matched = False
    for match in _SLIDE_BLOCK.finditer(reply):
        matched = True
        html = match.group(2).strip()
        if match.group(1):
            index = int(match.group(1)) - 1
            if 0 <= index < len(parent.slides):
                slides[index] = slides[index].model_copy(update={"html": html})
                continue
        elif selected_address in positions and not selection_used:
            index = positions[selected_address]
            slides[index] = slides[index].model_copy(update={"html": html})
            selection_used = True
            continue
        slides.append(DeckSlide(address=f"slides.agent-{uuid.uuid4().hex[:12]}", html=html))
    if not matched:
        raise DocumentRejected("the reply carries no <slide> markup to propose")
    if len(slides) > MAX_SLIDES:
        raise DocumentRejected(f"a deck holds at most {MAX_SLIDES} slides")
    return parent.model_copy(update={"slides": slides})


def merge_decisions(parent: Document, draft: Document, accepted: set[str]) -> Document:
    """Per-address resolution of a draft: accepted rows from the draft, the rest from the parent.

    A draft row that was added and not accepted is dropped; a row the parent
    has that the draft does not keep is kept (agent replies never delete).
    """
    old = {item.address: item for item in _items(parent)}
    merged: list[Any] = []
    for item in _items(draft):
        address = item.address
        if address in accepted:
            merged.append(item)
        elif address in old:
            merged.append(old.pop(address))
        else:
            continue
        old.pop(address, None)
    merged.extend(old.values())
    if isinstance(draft, DeckDocument):
        return draft.model_copy(update={"slides": merged})
    return draft.model_copy(update={"layers": merged})


class AgentRunRefused(ValueError):
    """The named Run cannot attribute this refinement to an agent."""

    def __init__(self, detail: str, *, status: int) -> None:
        super().__init__(detail)
        self.status = status


async def verified_agent_reply(
    run_reader: Any, *, run_id: str, principal_id: str, reply: str | None
) -> tuple[str, str, str]:
    """Bind a refinement to the canonical Run that produced it.

    `record_refinement` refuses any write without a Run id, but a Run id a
    client merely names is a claim. The reply is accepted as agent output only
    when the Run is visible to the caller through the Workspace-scoped reader,
    was the caller's own turn, completed, and its recorded answer is the reply:
    an exact match, or — when the Run recorded a truncated answer — a prefix
    match (the remainder past the recorded bound is the residual client
    assertion; the Run records at most `MAX_RECORDED_ANSWER_CHARS`).

    Returns ``(reply, node_run_id, attempt_id)``.
    """
    from maistro.runs.model import RunStatus
    from maistro.runs.scoped_reads import RunNotVisible

    if run_reader is None:
        raise AgentRunRefused("canonical Run inspection is not wired", status=503)
    try:
        run = await run_reader.get_run(run_id, principal_id=principal_id)
    except RunNotVisible:
        raise AgentRunRefused(f"Run {run_id} not found", status=404) from None
    if run is None:
        raise AgentRunRefused(f"Run {run_id} not found", status=404)
    if (run.actor_principal_id or "") != principal_id:
        raise AgentRunRefused("the Run was not this caller's own turn", status=403)
    if run.status is not RunStatus.COMPLETED:
        raise AgentRunRefused(
            f"the Run is {run.status.value}, not completed; nothing to review yet", status=409
        )
    text = _matched_reply(run.result, reply)
    node_run_id = attempt_id = ""
    node_runs = await run_reader.list_node_runs(run_id, principal_id=principal_id)
    if node_runs:
        node_run_id = node_runs[-1].node_run_id
        attempts = await run_reader.list_attempts(run_id, node_run_id, principal_id=principal_id)
        if attempts:
            attempt_id = attempts[-1].attempt_id
    return text, node_run_id, attempt_id


def _matched_reply(result: Any, reply: str | None) -> str:
    """The reply text, only when it is the Run's recorded answer."""
    recorded = result if isinstance(result, dict) else {}
    answer = recorded.get("answer")
    if not isinstance(answer, str) or not answer:
        raise AgentRunRefused("the Run recorded no answer", status=422)
    if recorded.get("answer_truncated"):
        if isinstance(reply, str) and reply.startswith(answer):
            return reply
    elif reply is None or reply == answer:
        return answer
    raise AgentRunRefused("the reply does not match the Run's recorded answer", status=422)


# ─── lineage bindings ─────────────────────────────────────────────────────────


def bind_lineage(
    *,
    workspace_id: str,
    design_project_id: str,
    org_id: str,
    editor: EditorKind,
    title: str,
    created_by: str,
) -> dict[str, Any]:
    lineage_id = f"lin-{uuid.uuid4().hex}"
    record = {
        "lineage_id": lineage_id,
        "workspace_id": workspace_id,
        "design_project_id": design_project_id,
        "org_id": org_id,
        "editor": editor,
        "title": title,
        "created_by": created_by,
        "created_at": datetime.now(UTC).isoformat(),
    }
    if not lineage_store.put_if_absent(lineage_id, record):  # pragma: no cover - uuid4 collision
        raise RuntimeError("lineage id collision")
    return record


def lineage_in_workspace(lineage_id: str, workspace_id: str) -> dict[str, Any] | None:
    """The binding, only when the lineage belongs to `workspace_id`."""
    record = lineage_store.get(lineage_id)
    if not isinstance(record, dict) or record.get("workspace_id") != workspace_id:
        return None
    return record


def lineages_in_workspace(
    workspace_id: str, *, design_project_id: str | None = None
) -> list[dict[str, Any]]:
    rows = [
        dict(record)
        for record in lineage_store.values()
        if isinstance(record, dict)
        and record.get("workspace_id") == workspace_id
        and (design_project_id is None or record.get("design_project_id") == design_project_id)
    ]
    return sorted(rows, key=lambda row: str(row.get("created_at", "")), reverse=True)


# ─── the version service ──────────────────────────────────────────────────────

_services: dict[int, CreativeArtifactService] = {}


def artifact_service(design_store: Any) -> CreativeArtifactService:
    """One `CreativeArtifactService` over the design store's own session factory."""
    factory = design_store.session_factory
    service = _services.get(id(factory))
    if service is None:
        service = CreativeArtifactService(PgArtifactVersionStore(session_factory=factory))
        _services[id(factory)] = service
    return service


def is_pending_agent_draft(version: ArtifactVersion | None) -> bool:
    return (
        version is not None and version.origin.value == "agent" and version.state.value == "draft"
    )


def version_payload(version: ArtifactVersion, editor: EditorKind) -> dict[str, Any]:
    """`ArtifactVersion.to_dict()` plus the parsed document, when it parses."""
    payload = version.to_dict()
    try:
        payload["document"] = parse_document(editor, version.content).model_dump()
    except DocumentRejected:
        payload["document"] = None
    return payload


def reset_for_tests() -> None:
    _services.clear()
    for key in list(lineage_store.keys()):
        lineage_store.pop(key, None)
