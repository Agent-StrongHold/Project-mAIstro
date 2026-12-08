"""Schema-driven external interaction surfaces (#2720, epic #2703 A7).

A governed human pause — approval, clarification, structured input,
review/edit, artifact submission — is canonical execution state: the durable
store parks a ``NodeRun`` in ``RunStatus.PAUSED`` and nothing else decides when
it moves. This module is the *representation* half of that pause for a host
outside the product: an isolated external page whose visitor holds no mAIstro
account and has no navigation entry. It turns an untrusted surface schema plus
host-supplied canonical identifiers into (a) a versioned surface descriptor,
(b) accessible script-free HTML, and (c) a validated submission resolved to an
already-governed seam. It never settles anything itself, opens no session,
reads no store, and performs no I/O.

Reuse of the accepted contracts, deliberately rather than in parallel:

* **Adaptive UI representation contract** (:mod:`maistro.extensions.ui`, #967):
  the same :class:`~maistro.extensions.ui.SandboxPolicy` produces the rendered
  page's header-ready CSP, and every resolution names a route out of the closed
  :data:`~maistro.extensions.ui.GOVERNED_ROUTES` table. A surface adds no seam of
  its own — all five kinds answer through ``answer_hitl`` (and may withdraw
  through ``cancel_hitl``), the same door the product's internal HITL surface
  uses (#244/#737), so there is no second settlement path for an external human.
* **Canonical projection allowlist**: :data:`~maistro.extensions.ui.BINDABLE_FIELDS`
  supplies the reserved answer-key vocabulary a submission may never carry, so an
  external answer cannot restate canonical state.
* **Graph/HITL contract** (#48/#244/#737): the ``paused_reason`` vocabulary is
  mirrored as literals here, exactly as :mod:`maistro.extensions.ui` mirrors the
  cancellable Run-status vocabulary, because this layer holds no import edge into
  canonical execution truth (#981).
  ``packages/maistro-core/tests/test_external_interaction_surface.py`` pins the
  mirror to the node package, so a new pause reason arrives only as a reviewed
  change on both sides.

The three acceptance properties, and the mechanism each one actually gets:

1. **Real accessible UI rendering a versioned schema, validating input,
  supporting conditional decisions/questions, safely handling uploads and
  untrusted content.** :data:`EXTERNAL_SCHEMA_VERSION` is the only accepted
  envelope (unknown versions fail closed instead of rendering something nobody
  reviewed). :func:`render_surface_page` emits semantic, label-associated,
  ARIA-annotated HTML built from native form controls with their constraint
  attributes, and no JavaScript: conditional fields stay in the document marked
  with their rule, so the page is operable and keyboard-reachable with scripting
  disabled while :func:`validate_response` re-decides relevance server-side.
  Uploads are bounded by :func:`guard_attachment` *before* any byte is read, and
  every text value — surface title, instructions coming from node-authored
  context, a draft under review — is escaped untrusted content.
2. **No client-side authority.** Nothing a client sends can name a canonical
  identifier, a lifecycle status, or a target: canonical path parameters come
  from the host's arguments in :func:`resolve_submission`, an answer key colliding
  with canonical state raises :class:`ClientAuthorityRejected`, undeclared keys are
  refused, answers to questions the surface did not ask are dropped, and the
  rendered page carries no scripts, no inline handlers, no remote origins, and no
  authentication or signup affordance.
3. **Scope cannot widen by hostile schema.** The document is parsed from an
  allowlist: closed key sets per object, closed kind/type/operator/media-type
  vocabularies, server ceilings on fields, decisions, conditions, sizes and
  lengths that a document may only narrow, and a refused authority vocabulary
  (:data:`FORBIDDEN_KEYS` — ``route``, ``method``, ``url``, ``permissions``,
  ``run_id``, ``script``, ``regex``, …) checked wherever it appears. There is no
  extension point that accepts a callback, an expression, a regular expression,
  or a script, so a hostile schema has nothing to widen into: the most it can ask
  for is a narrower surface than the host permits.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from typing import Any

from maistro.extensions.manifest import sha256_hex
from maistro.extensions.ui import BINDABLE_FIELDS, GOVERNED_ROUTES, SandboxPolicy

__all__ = [
    "EXTERNAL_SCHEMA_VERSION",
    "INTERACTION_KINDS",
    "AttachmentDeclaration",
    "ClientAuthorityRejected",
    "ExternalSubmissionCall",
    "ExternalSurfaceError",
    "InteractionSurface",
    "ResponseRejected",
    "SurfaceDocument",
    "SurfaceSchemaRejected",
    "UploadRejected",
    "ValidatedResponse",
    "parse_interaction_surface",
    "render_surface_document",
    "render_surface_page",
    "resolve_submission",
    "surface_from_pause",
    "surface_response_headers",
    "validate_response",
]

#: The only surface-schema envelope this platform renders. An unknown version
#: fails closed: forward-compatible guessing would ship markup nobody reviewed.
EXTERNAL_SCHEMA_VERSION = 1

KIND_APPROVAL = "approval"
KIND_CLARIFICATION = "clarification"
KIND_STRUCTURED_INPUT = "structured_input"
KIND_REVIEW_EDIT = "review_edit"
KIND_ARTIFACT_SUBMISSION = "artifact_submission"

#: The five interaction kinds A7 renders. Each maps to a canonical pause kind;
#: none of them owns a lifecycle transition.
INTERACTION_KINDS: frozenset[str] = frozenset(
    {
        KIND_APPROVAL,
        KIND_CLARIFICATION,
        KIND_STRUCTURED_INPUT,
        KIND_REVIEW_EDIT,
        KIND_ARTIFACT_SUBMISSION,
    }
)

#: Canonical human ``paused_reason`` literals (``maistro.graph.nodes.base``) mapped
#: to the kind of surface each warrants. Mirrored on purpose — see the module
#: docstring for why there is no import edge, and
#: ``test_human_pause_reasons_are_exactly_the_projected_ones`` for the pin that
#: keeps the mirror from drifting when a new human node kind lands.
PAUSE_REASON_KINDS: Mapping[str, str] = {
    "awaiting_human_answer": KIND_CLARIFICATION,
    "awaiting_human_approval": KIND_APPROVAL,
    "awaiting_human_review": KIND_REVIEW_EDIT,
    "awaiting_human_decision": KIND_STRUCTURED_INPUT,
    "awaiting_role_delegate": KIND_STRUCTURED_INPUT,
    "awaiting_remote_delegation": KIND_STRUCTURED_INPUT,
}

#: The governed seams an external surface may resolve through. Both already
#: exist; nothing here can name a third.
SURFACE_INTENTS: frozenset[str] = frozenset({"answer_hitl", "cancel_hitl"})

#: The submitted key carrying the chosen decision's action token. Conditions may
#: reference it by the same name, which is how a conditional question hangs off a
#: decision rather than off a text field.
DECISION_FIELD = "decision"

# ── Server ceilings. A schema may narrow these, never raise them. ──────────
MAX_DOCUMENT_BYTES = 64 * 1024
MAX_FIELDS = 40
MAX_DECISIONS = 6
MAX_CONDITIONS = 40
MAX_ID_CHARS = 160
MAX_TITLE_CHARS = 300
MAX_INSTRUCTION_CHARS = 20_000
MAX_LABEL_CHARS = 200
MAX_HELP_CHARS = 1_000
MAX_OPTIONS = 100
MAX_OPTION_CHARS = 200
MAX_TEXT_CHARS = 100_000
MAX_NUMBER_ABS = 1e15
MAX_ATTACHMENTS_PER_FIELD = 10
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
MAX_FILENAME_CHARS = 255

_TOKEN_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

#: Closed vocabularies. A document naming anything outside them is rejected, so
#: the vocabulary *is* the scope boundary.
FIELD_TYPES: frozenset[str] = frozenset(
    {
        "text",
        "textarea",
        "number",
        "boolean",
        "single_choice",
        "multi_choice",
        "editor",
        "attachment",
    }
)
CONDITION_OPS: frozenset[str] = frozenset(
    {"equals", "not_equals", "one_of", "not_one_of", "present", "absent"}
)

#: Media types an external host will accept as an artifact submission at all.
#: Deliberately excludes every format a browser can execute or that can carry
#: script markup (html, xhtml, svg, xml, any ``+xml``, scripts, executables): an
#: uploaded artifact is data for the governed consumer to read, never content for
#: a renderer to run.
SAFE_MEDIA_TYPES: frozenset[str] = frozenset(
    {
        "application/json",
        "application/pdf",
        "application/vnd.oasis.opendocument.text",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "audio/mpeg",
        "audio/wav",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/webp",
        "text/csv",
        "text/markdown",
        "text/plain",
        "video/mp4",
    }
)

#: Suffixes that are never acceptable, checked against *every* dot-suffix a name
#: carries rather than just the last — the double-extension spoof
#: (``report.pdf.html``) is exactly what a naive last-suffix check misses.
DANGEROUS_SUFFIXES: frozenset[str] = frozenset(
    {
        "apk",
        "bat",
        "cmd",
        "com",
        "exe",
        "htm",
        "html",
        "iso",
        "jar",
        "js",
        "jsx",
        "mjs",
        "msi",
        "php",
        "ps1",
        "sh",
        "svg",
        "vbs",
        "xhtml",
    }
)

#: The authority vocabulary. These names may not appear as a key anywhere in a
#: surface document, nor as a field name, nor inside a submission. A schema that
#: could name a route, a permission, a callback, or a regex could ask the host to
#: do something the host never decided to allow; this table makes that ask a
#: parse failure instead of a policy question.
FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "action_url",
        "allow",
        "approval_request_id",
        "callback",
        "capabilities",
        "claim",
        "command",
        "cors",
        "csp",
        "endpoint",
        "exec",
        "expected_approval_request_id",
        "grant",
        "handler",
        "headers",
        "href",
        "html",
        "intent",
        "javascript",
        "method",
        "next",
        "onclick",
        "onerror",
        "onload",
        "origin",
        "pattern",
        "permissions",
        "post_to",
        "principal",
        "regex",
        "role",
        "route",
        "run_id",
        "sandbox",
        "scope",
        "script",
        "security",
        "sql",
        "status",
        "store",
        "style",
        "target_url",
        "template",
        "token",
        "transform",
        "url",
        "user",
        "webhook",
    }
)


def _canonical_field_names() -> set[str]:
    """Every bindable canonical field name, across all supported kinds."""
    return {name for fields in BINDABLE_FIELDS.values() for name in fields}


#: Answer keys a submission may never carry: the canonical projection
#: vocabulary (from the adaptive UI contract) plus the durable store's own pause
#: receipt and graph-state fields. This is the external-door mirror of
#: ``routes.hitl._RESERVED_ANSWER_KEY`` and the same rule
#: :meth:`maistro.extensions.ui.UiProjectionService.dispatch` applies.
RESERVED_ANSWER_KEYS: frozenset[str] = frozenset(
    {
        *_canonical_field_names(),
        "_pause",
        "graph_state",
        "node_runs",
        "paused_at",
        "paused_reason",
        "pauses",
        "project_id",
        "workspace_id",
    }
)


# ─────────────────────────────────────────────────────────────────────────
# Errors
# ─────────────────────────────────────────────────────────────────────────


class ExternalSurfaceError(ValueError):
    """Base class for schema-driven external interaction surface failures."""


class SurfaceSchemaRejected(ExternalSurfaceError):
    """The surface document is not a renderable, governable schema.

    Raised only while parsing. A rejected document renders nothing at all: there
    is no partial surface, no defaulting-in of a field nobody reviewed, and no
    fallback vocabulary.
    """


class ResponseRejected(ExternalSurfaceError):
    """A submission does not satisfy the surface's declared schema."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors: tuple[str, ...] = tuple(errors)
        super().__init__("; ".join(self.errors))


class ClientAuthorityRejected(ExternalSurfaceError):
    """A submission tried to carry canonical state or a governed target.

    The external-door mirror of :class:`maistro.extensions.ui.ClientStateRejected`:
    canonical fields and the store's pause receipt are server-side facts, so a
    client that posts them is refused rather than believed.
    """


class UploadRejected(ExternalSurfaceError):
    """An upload declaration violates the surface's bounds or the platform's."""


# ─────────────────────────────────────────────────────────────────────────
# Models
# ─────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class SurfaceField:
    """One declared input, fully bounded at parse time."""

    name: str
    type: str
    label: str
    required: bool
    help_text: str = ""
    default: Any = None
    options: tuple[str, ...] = ()
    min_length: int | None = None
    max_length: int | None = None
    min_value: float | int | None = None
    max_value: float | int | None = None
    accept: tuple[str, ...] = ()
    max_bytes: int = MAX_ATTACHMENT_BYTES
    max_count: int = 1


@dataclass(frozen=True, slots=True)
class SurfaceDecision:
    """One terminal choice an approval or decision surface offers.

    ``value`` is the payload the governed seam receives; ``approved`` is declared
    only for approval kinds, where the existing answer contract requires a strict
    boolean. Neither can name a route or a lifecycle transition.
    """

    action: str
    label: str
    value: Any
    approved: bool | None = None


@dataclass(frozen=True, slots=True)
class SurfaceCondition:
    """One declarative visibility/requirement rule over already-declared input."""

    source_field: str
    operator: str
    target_field: str
    value: Any = None
    visible: bool | None = None
    required: bool | None = None


@dataclass(frozen=True, slots=True)
class InteractionSurface:
    """An inspected, immutable surface schema plus its anchored digest.

    ``source_sha256`` pins the exact document that was inspected, so a rendered
    page can state which schema it came from and a host can refuse a submission
    made against a surface that has since been replaced.
    """

    schema_version: int
    interaction_id: str
    kind: str
    title: str
    fields: tuple[SurfaceField, ...]
    instructions: str = ""
    expires_at: datetime | None = None
    decisions: tuple[SurfaceDecision, ...] = ()
    conditions: tuple[SurfaceCondition, ...] = ()
    source_sha256: str = ""

    def field(self, name: str) -> SurfaceField | None:
        """The declared field ``name``, if this surface declares one."""
        for declared in self.fields:
            if declared.name == name:
                return declared
        return None

    def decision(self, action: str) -> SurfaceDecision | None:
        """The declared decision whose action token is ``action``."""
        for declared in self.decisions:
            if declared.action == action:
                return declared
        return None

    def is_expired(self, now: datetime) -> bool:
        """Whether ``now`` is past the surface's declared deadline."""
        return self.expires_at is not None and now >= self.expires_at

    def has_attachments(self) -> bool:
        """Whether any declared field accepts an upload."""
        return any(declared.type == "attachment" for declared in self.fields)


@dataclass(frozen=True, slots=True)
class AttachmentDeclaration:
    """A server-checked description of one submitted upload.

    It holds no bytes and no location on purpose: the surface never receives
    file content, only a declaration the host has already bounded, so an external
    visitor cannot make this module allocate, unzip, sniff, or store anything.
    """

    field: str
    filename: str
    content_type: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ValidatedResponse:
    """The normalized, server-accepted answer to one surface."""

    values: Mapping[str, Any]
    visible_fields: tuple[str, ...]
    attachments: tuple[AttachmentDeclaration, ...] = ()
    decision: SurfaceDecision | None = None
    ignored_fields: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SurfaceDocument:
    """A rendered surface: its descriptor, HTML projection, and CSP."""

    descriptor: Mapping[str, Any]
    body_html: str
    csp: str
    surface_sha256: str


@dataclass(frozen=True, slots=True)
class ExternalSubmissionCall:
    """A resolved governed call — the only executable-looking thing here.

    ``method``/``path`` come from :data:`~maistro.extensions.ui.GOVERNED_ROUTES`
    with canonical parameters substituted from the host's own values, and
    ``permissions_required`` restates the seam's declaration so a host can audit
    it. Executing it stays the host's decision under the principal's authority:
    nothing here authorizes, settles, or records anything.
    """

    intent: str
    method: str
    path: str
    body: Mapping[str, Any]
    principal: str
    permissions_required: tuple[str, ...]
    surface_sha256: str


# ─────────────────────────────────────────────────────────────────────────
# Parse: the allowlist that bounds what a hostile schema can ask for
# ─────────────────────────────────────────────────────────────────────────


def _reject(detail: str) -> SurfaceSchemaRejected:
    return SurfaceSchemaRejected(f"external surface rejected: {detail}")


def _document_bytes(document: Mapping[str, Any] | str | bytes) -> bytes:
    if isinstance(document, bytes):
        return document
    if isinstance(document, str):
        return document.encode("utf-8")
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _load(document: Mapping[str, Any] | str | bytes) -> Mapping[str, Any]:
    raw = _document_bytes(document)
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise _reject(f"document exceeds the {MAX_DOCUMENT_BYTES} byte ceiling")
    if isinstance(document, Mapping):
        return document
    try:
        loaded = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise _reject(f"document is not valid JSON: {exc}") from exc
    if not isinstance(loaded, Mapping):
        raise _reject("document must be a JSON object")
    return loaded


def _check_no_authority_keys(raw: Mapping[str, Any], what: str) -> None:
    smuggled = sorted(set(raw) & FORBIDDEN_KEYS)
    if smuggled:
        raise _reject(
            f"{what} declares {smuggled}, which is a server-side decision; a surface "
            "document may describe content only"
        )


def _require_keys(
    raw: Mapping[str, Any], *, allowed: frozenset[str], required: frozenset[str], what: str
) -> None:
    _check_no_authority_keys(raw, what)
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise _reject(f"{what} declares unknown keys {unknown}; allowed are {sorted(allowed)}")
    missing = sorted(required - set(raw))
    if missing:
        raise _reject(f"{what} is missing required keys {missing}")


def _token(value: object, what: str) -> str:
    if not isinstance(value, str) or _TOKEN_RE.match(value) is None:
        raise _reject(f"{what} must be a lowercase identifier token, got {value!r}")
    return value


def _text(value: object, what: str, *, max_chars: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise _reject(f"{what} must be a string")
    if _CONTROL_RE.search(value):
        raise _reject(f"{what} contains control characters")
    if len(value) > max_chars:
        raise _reject(f"{what} exceeds {max_chars} characters")
    if not value.strip() and not allow_empty:
        raise _reject(f"{what} must not be empty")
    return value


def _bounded_int(raw: Mapping[str, Any], key: str, *, ceiling: int, what: str) -> int | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > ceiling:
        raise _reject(f"{what} {key} must be an integer between 0 and {ceiling}")
    return value


def _scalar(value: object, what: str) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _text(value, what, max_chars=MAX_OPTION_CHARS, allow_empty=True)
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or abs(value) == float("inf")):
            raise _reject(f"{what} must be a finite number")
        if abs(value) > MAX_NUMBER_ABS:
            raise _reject(f"{what} exceeds the numeric ceiling {MAX_NUMBER_ABS:g}")
        return value
    raise _reject(f"{what} must be a JSON scalar (string, number, boolean, or null)")


_COMMON_FIELD_KEYS = frozenset({"name", "type", "label", "required", "help_text", "default"})
_FIELD_TYPE_KEYS: Mapping[str, frozenset[str]] = {
    "text": frozenset({"min_length", "max_length"}),
    "textarea": frozenset({"min_length", "max_length"}),
    "editor": frozenset({"min_length", "max_length"}),
    "number": frozenset({"min_value", "max_value"}),
    "boolean": frozenset(),
    "single_choice": frozenset({"options"}),
    "multi_choice": frozenset({"options"}),
    "attachment": frozenset({"accept", "max_bytes", "max_count"}),
}


def _options_of(raw: Mapping[str, Any], what: str) -> tuple[str, ...] | None:
    if "options" not in raw:
        return None
    options = raw["options"]
    if not isinstance(options, Sequence) or isinstance(options, (str, bytes)):
        raise _reject(f"{what} options must be a list of strings")
    if not options or len(options) > MAX_OPTIONS:
        raise _reject(f"{what} must declare between 1 and {MAX_OPTIONS} options")
    cleaned = tuple(_text(item, f"{what} option", max_chars=MAX_OPTION_CHARS) for item in options)
    if len(set(cleaned)) != len(cleaned):
        raise _reject(f"{what} repeats an option")
    return cleaned


def _accept_list(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise _reject(f"{what} accept must be a list of media types")
    if not value or len(value) > len(SAFE_MEDIA_TYPES):
        raise _reject(f"{what} must declare between 1 and {len(SAFE_MEDIA_TYPES)} media types")
    cleaned = tuple(_text(item, f"{what} accept", max_chars=200).lower() for item in value)
    if len(set(cleaned)) != len(cleaned):
        raise _reject(f"{what} repeats a media type")
    return cleaned


def _accept_of(raw: Mapping[str, Any], what: str) -> tuple[str, ...] | None:
    """The declared accept list, intersected with the platform's own allowlist."""
    if "accept" not in raw:
        return None
    cleaned = _accept_list(raw["accept"], what)
    unsafe = sorted({item for item in cleaned if item not in SAFE_MEDIA_TYPES})
    if unsafe:
        raise _reject(
            f"{what} accepts {unsafe}, which no external surface may take; allowed: "
            f"{sorted(SAFE_MEDIA_TYPES)}"
        )
    return cleaned


def _max_bytes_of(raw: Mapping[str, Any], what: str) -> int:
    value = raw.get("max_bytes", MAX_ATTACHMENT_BYTES)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _reject(f"{what} max_bytes must be a positive integer")
    if value > MAX_ATTACHMENT_BYTES:
        raise _reject(
            f"{what} max_bytes {value} exceeds the server ceiling {MAX_ATTACHMENT_BYTES}; "
            "a surface may only narrow it"
        )
    return value


def _is_list_like(value: object) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


def _choice_default(name: str, value: Any, declared: tuple[str, ...]) -> Any:
    items = list(value) if _is_list_like(value) else [value]
    for item in items:
        if item not in declared:
            raise _reject(f"field {name!r} default {item!r} is not one of the declared options")
    return list(value) if _is_list_like(value) else value


def _default_of(
    raw: Mapping[str, Any], name: str, kind: str, options: tuple[str, ...] | None
) -> Any:
    if "default" not in raw:
        return None
    value = raw["default"]
    if kind == "attachment":
        raise _reject(f"field {name!r} of type attachment cannot declare a default")
    if kind in {"single_choice", "multi_choice"}:
        return _choice_default(name, value, options or ())
    if kind == "boolean" and not isinstance(value, bool):
        raise _reject(f"field {name!r} default must be a boolean")
    return _scalar(value, f"field {name!r} default")


def _field_kind(raw: Mapping[str, Any]) -> str:
    kind = raw.get("type")
    if not isinstance(kind, str) or kind not in FIELD_TYPES:
        raise _reject(
            f"field type {kind!r} is not a supported input type; allowed: {sorted(FIELD_TYPES)}"
        )
    return kind


def _field_name(raw: Mapping[str, Any]) -> str:
    name = _token(raw["name"], "field name")
    if name in RESERVED_ANSWER_KEYS or name == DECISION_FIELD:
        raise _reject(
            f"field name {name!r} is reserved for canonical state; a surface may not "
            "declare a field that restates execution truth"
        )
    return name


def _require_options_shape(name: str, kind: str, options: tuple[str, ...] | None) -> None:
    is_choice = kind in {"single_choice", "multi_choice"}
    if is_choice and options is None:
        raise _reject(f"field {name!r} of type {kind} must declare options")
    if options is not None and not is_choice:
        raise _reject(f"field {name!r} of type {kind} must not declare options")


def _parse_field(raw: object) -> SurfaceField:
    if not isinstance(raw, Mapping):
        raise _reject("each field must be an object")
    kind = _field_kind(raw)
    allowed = frozenset(_COMMON_FIELD_KEYS | _FIELD_TYPE_KEYS[kind])
    _require_keys(raw, allowed=allowed, required=frozenset({"name", "type", "label"}), what="field")
    name = _field_name(raw)
    required = raw.get("required", False)
    if not isinstance(required, bool):
        raise _reject(f"field {name!r} required must be a boolean")
    options = _options_of(raw, f"field {name!r}")
    _require_options_shape(name, kind, options)
    accept = _accept_of(raw, f"field {name!r}")
    if kind == "attachment" and accept is None:
        raise _reject(f"field {name!r} of type attachment must declare its accept list")
    return SurfaceField(
        name=name,
        type=kind,
        label=_text(raw["label"], f"field {name!r} label", max_chars=MAX_LABEL_CHARS),
        required=required,
        help_text=_text(
            raw.get("help_text", ""),
            f"field {name!r} help_text",
            max_chars=MAX_HELP_CHARS,
            allow_empty=True,
        ),
        default=_default_of(raw, name, kind, options),
        options=options or (),
        min_length=_bounded_int(raw, "min_length", ceiling=MAX_TEXT_CHARS, what=f"field {name!r}"),
        max_length=_bounded_int(raw, "max_length", ceiling=MAX_TEXT_CHARS, what=f"field {name!r}"),
        min_value=_number_bound(raw, "min_value", name),
        max_value=_number_bound(raw, "max_value", name),
        accept=accept or (),
        max_bytes=_max_bytes_of(raw, f"field {name!r}"),
        max_count=_bounded_int(
            raw, "max_count", ceiling=MAX_ATTACHMENTS_PER_FIELD, what=f"field {name!r}"
        )
        or 1,
    )


def _number_bound(raw: Mapping[str, Any], key: str, name: str) -> float | int | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _reject(f"field {name!r} {key} must be a number")
    if abs(value) > MAX_NUMBER_ABS:
        raise _reject(f"field {name!r} {key} exceeds the numeric ceiling {MAX_NUMBER_ABS:g}")
    return value


def _parse_decision(raw: object, *, is_approval: bool) -> SurfaceDecision:
    if not isinstance(raw, Mapping):
        raise _reject("each decision must be an object")
    _require_keys(
        raw,
        allowed=frozenset({"action", "label", "value", "approved"}),
        required=frozenset({"action", "label", "value"}),
        what="decision",
    )
    action = _token(raw["action"], "decision action")
    has_approved = "approved" in raw
    if has_approved != is_approval:
        raise _reject(
            f"decision {action!r} {'must' if is_approval else 'must not'} declare `approved`: "
            "only an approval surface states a boolean approval"
        )
    approved = raw.get("approved")
    if is_approval and not isinstance(approved, bool):
        raise _reject(f"decision {action!r} approved must be a boolean")
    return SurfaceDecision(
        action=action,
        label=_text(raw["label"], f"decision {action!r} label", max_chars=MAX_LABEL_CHARS),
        value=_scalar(raw["value"], f"decision {action!r} value"),
        approved=approved if is_approval else None,
    )


def _condition_parts(raw: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    condition, effect = raw["if"], raw["then"]
    if not isinstance(condition, Mapping) or not isinstance(effect, Mapping):
        raise _reject("a condition's `if` and `then` must both be objects")
    _require_keys(
        condition,
        allowed=frozenset({"field", "op", "value"}),
        required=frozenset({"field", "op"}),
        what="condition.if",
    )
    _require_keys(
        effect,
        allowed=frozenset({"field", "visible", "required"}),
        required=frozenset({"field"}),
        what="condition.then",
    )
    return condition, effect


def _condition_value(value: object) -> Any:
    """A condition's comparison value: a scalar, or a bounded list of scalars."""
    if isinstance(value, list):
        if not value or len(value) > MAX_OPTIONS:
            raise _reject(f"a condition value list must hold 1 to {MAX_OPTIONS} entries")
        return [_scalar(item, "condition.if.value") for item in value]
    return _scalar(value, "condition.if.value")


def _condition_field(raw: Mapping[str, Any], *, what: str, declared: set[str], label: str) -> str:
    name = _text(raw["field"], what, max_chars=MAX_ID_CHARS)
    if name not in declared:
        raise _reject(f"condition {label} {name!r}")
    return name


def _condition_operator(condition: Mapping[str, Any]) -> str:
    operator = condition["op"]
    if not isinstance(operator, str) or operator not in CONDITION_OPS:
        raise _reject(
            f"condition operator {operator!r} is not supported; allowed: {sorted(CONDITION_OPS)}"
        )
    return operator


def _condition_operand(condition: Mapping[str, Any], operator: str) -> Any:
    if operator in {"equals", "not_equals"} and "value" not in condition:
        raise _reject(f"condition operator {operator!r} requires a value")
    value = _condition_value(condition.get("value"))
    if operator in {"one_of", "not_one_of"} and not isinstance(value, list):
        raise _reject(f"condition operator {operator!r} requires a list value")
    return value


def _condition_effect(effect: Mapping[str, Any]) -> tuple[bool | None, bool | None]:
    visible, required = effect.get("visible"), effect.get("required")
    if visible is None and required is None:
        raise _reject("a condition must change `visible`, `required`, or both")
    for key, flag in (("visible", visible), ("required", required)):
        if flag is not None and not isinstance(flag, bool):
            raise _reject(f"condition.then.{key} must be a boolean")
    return visible, required


def _parse_condition(raw: object, *, declared: set[str]) -> SurfaceCondition:
    if not isinstance(raw, Mapping):
        raise _reject("each condition must be an object")
    _require_keys(
        raw, allowed=frozenset({"if", "then"}), required=frozenset({"if", "then"}), what="condition"
    )
    condition, effect = _condition_parts(raw)
    source = _condition_field(
        condition,
        what="condition.if.field",
        declared=declared,
        label="references undeclared source",
    )
    target = _condition_field(
        effect, what="condition.then.field", declared=declared, label="targets undeclared field"
    )
    operator = _condition_operator(condition)
    visible, required = _condition_effect(effect)
    return SurfaceCondition(
        source_field=source,
        operator=operator,
        target_field=target,
        value=_condition_operand(condition, operator),
        visible=visible,
        required=required,
    )


def _expiry_of(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _reject("expires_at must be an ISO-8601 string or null")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _reject(f"expires_at is not ISO-8601: {exc}") from exc
    if parsed.tzinfo is None:
        raise _reject("expires_at must carry an explicit timezone offset")
    return parsed.astimezone(UTC)


def parse_interaction_surface(document: Mapping[str, Any] | str | bytes) -> InteractionSurface:
    """Inspect an untrusted surface document into an immutable anchored surface.

    Every refusal is fail-closed and names the violated bound: an unknown
    envelope version, an unknown kind, a key outside the allowlist, a field,
    decision, or condition count over the server ceiling, a media type the
    platform will not take, a condition over an undeclared field or a cycle, or
    any entry of :data:`FORBIDDEN_KEYS` anywhere in the document.
    """
    raw = _load(document)
    _require_keys(
        raw,
        allowed=frozenset(
            {
                "schema_version",
                "interaction_id",
                "kind",
                "title",
                "instructions",
                "expires_at",
                "fields",
                "decisions",
                "conditions",
            }
        ),
        required=frozenset({"schema_version", "interaction_id", "kind", "title", "fields"}),
        what="surface",
    )
    version = raw["schema_version"]
    if version != EXTERNAL_SCHEMA_VERSION:
        raise _reject(
            f"schema_version {version!r} is not version {EXTERNAL_SCHEMA_VERSION}; this "
            "platform renders no other surface envelope"
        )
    kind = _token(raw["kind"], "kind")
    if kind not in INTERACTION_KINDS:
        raise _reject(f"kind {kind!r} is not an interaction this surface renders")
    fields = _parse_fields(raw["fields"])
    decisions = _parse_decisions(raw.get("decisions", ()), kind=kind)
    declared = {field.name for field in fields} | ({DECISION_FIELD} if decisions else set())
    conditions = _parse_conditions(raw.get("conditions", ()), declared=declared, fields=fields)
    return InteractionSurface(
        schema_version=EXTERNAL_SCHEMA_VERSION,
        interaction_id=_text(raw["interaction_id"], "interaction_id", max_chars=MAX_ID_CHARS),
        kind=kind,
        title=_text(raw["title"], "title", max_chars=MAX_TITLE_CHARS),
        fields=fields,
        instructions=_text(
            raw.get("instructions", ""),
            "instructions",
            max_chars=MAX_INSTRUCTION_CHARS,
            allow_empty=True,
        ),
        expires_at=_expiry_of(raw.get("expires_at")),
        decisions=decisions,
        conditions=conditions,
        source_sha256=sha256_hex(_document_bytes(document)),
    )


def _parse_fields(value: object) -> tuple[SurfaceField, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise _reject("`fields` must be a list")
    if not value or len(value) > MAX_FIELDS:
        raise _reject(f"a surface must declare between 1 and {MAX_FIELDS} fields")
    fields = tuple(_parse_field(raw) for raw in value)
    names = [field.name for field in fields]
    if len(set(names)) != len(names):
        raise _reject(f"fields repeat a name: {names}")
    return fields


def _require_approval_balance(decisions: Sequence[SurfaceDecision]) -> None:
    """An approval must offer both a way in and a way out.

    This is the scope rule the issue asks for, applied to the interaction itself:
    a document (or a graph author) cannot ship an approval whose only option is
    to approve.
    """
    if not decisions:
        raise _reject("an approval surface must offer at least one decision")
    if not any(decision.approved is True for decision in decisions):
        raise _reject("an approval surface must offer an approving decision")
    if not any(decision.approved is False for decision in decisions):
        raise _reject("an approval surface must offer a rejecting decision")


def _parse_decisions(value: object, *, kind: str) -> tuple[SurfaceDecision, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise _reject("`decisions` must be a list")
    if len(value) > MAX_DECISIONS:
        raise _reject(f"a surface may declare at most {MAX_DECISIONS} decisions")
    is_approval = kind == KIND_APPROVAL
    decisions = tuple(_parse_decision(raw, is_approval=is_approval) for raw in value)
    actions = [decision.action for decision in decisions]
    if len(set(actions)) != len(actions):
        raise _reject(f"decisions repeat an action: {actions}")
    if is_approval:
        _require_approval_balance(decisions)
    return decisions


def _parse_conditions(
    value: object, *, declared: set[str], fields: Sequence[SurfaceField]
) -> tuple[SurfaceCondition, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise _reject("`conditions` must be a list")
    if len(value) > MAX_CONDITIONS:
        raise _reject(f"a surface may declare at most {MAX_CONDITIONS} conditions")
    conditions = tuple(_parse_condition(raw, declared=declared) for raw in value)
    _reject_attachment_targets(conditions, fields)
    _reject_condition_cycles(conditions)
    return conditions


def _reject_attachment_targets(
    conditions: Sequence[SurfaceCondition], fields: Sequence[SurfaceField]
) -> None:
    attachment_names = {field.name for field in fields if field.type == "attachment"}
    for condition in conditions:
        if condition.target_field in attachment_names:
            raise _reject(
                f"condition on {condition.source_field!r} targets attachment field "
                f"{condition.target_field!r}: an upload slot is always offered, never conditional"
            )


def _reject_condition_cycles(conditions: Sequence[SurfaceCondition]) -> None:
    """Refuse a condition cycle: a conditional chain must terminate."""
    edges: dict[str, set[str]] = {}
    for condition in conditions:
        edges.setdefault(condition.source_field, set()).add(condition.target_field)
    visiting: set[str] = set()
    visited: set[str] = set()

    def walk(node: str, trail: tuple[str, ...]) -> None:
        if node in visiting:
            raise _reject(f"conditions form a cycle: {' -> '.join([*trail, node])}")
        if node in visited:
            return
        visiting.add(node)
        for target in edges.get(node, ()):
            walk(target, (*trail, node))
        visiting.discard(node)
        visited.add(node)

    for source in tuple(edges):
        walk(source, ())


# ─────────────────────────────────────────────────────────────────────────
# Canonical pause → surface
# ─────────────────────────────────────────────────────────────────────────


def surface_from_pause(
    *,
    run_id: str,
    node_id: str,
    paused_reason: str,
    payload: Mapping[str, Any],
    expires_at: datetime | None = None,
) -> InteractionSurface:
    """Project one canonical human pause as a schema-driven surface.

    The pause payload is *untrusted*: a graph authored it, and a graph author is
    not the host. It may therefore supply only content — the prompt, its kind, its
    declared choices, its context text — and it goes through the same fail-closed
    parser an external document passes through. Anything else in it (an approval
    receipt, a canonical identifier, a lifecycle status, a target) never reaches
    the page: it is either dropped from the projection or rejected by the parser.
    """
    kind = PAUSE_REASON_KINDS.get(paused_reason)
    if kind is None:
        raise _reject(f"pause reason {paused_reason!r} is not a human interaction")
    if not run_id.strip() or not node_id.strip():
        raise _reject("run_id and node_id are required to project a pause")
    document: dict[str, Any] = {
        "schema_version": EXTERNAL_SCHEMA_VERSION,
        "interaction_id": f"{run_id}:{node_id}",
        "kind": kind,
        "title": _pause_title(payload, kind=kind),
        "instructions": _pause_instructions(payload),
        "fields": _pause_fields(payload, kind=kind),
    }
    if kind == KIND_APPROVAL:
        document["decisions"] = _approval_decisions()
    if expires_at is not None:
        document["expires_at"] = expires_at.isoformat()
    return parse_interaction_surface(document)


def _pause_title(payload: Mapping[str, Any], *, kind: str) -> str:
    question = payload.get("question")
    if isinstance(question, str) and question.strip():
        return question[:MAX_TITLE_CHARS]
    return {
        KIND_APPROVAL: "Approval requested",
        KIND_CLARIFICATION: "An answer is needed",
        KIND_REVIEW_EDIT: "Review requested",
        KIND_STRUCTURED_INPUT: "Input requested",
        KIND_ARTIFACT_SUBMISSION: "Artifact requested",
    }[kind]


def _pause_instructions(payload: Mapping[str, Any]) -> str:
    # `context_markdown` is node-authored, therefore untrusted: it is carried as
    # plain text and escaped at render time, never as markup.
    for key in ("instructions", "context_markdown", "context", "summary", "reason"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return _plain_text(value[:MAX_INSTRUCTION_CHARS])
    return ""


def _plain_text(value: str) -> str:
    """Strip invisible control characters from untrusted text, keeping its sense.

    Deliberately does not escape: escaping is the renderer's one job, and doing it
    here as well would double-escape what the human reads.
    """
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)


def _pause_fields(payload: Mapping[str, Any], *, kind: str) -> list[dict[str, Any]]:
    if kind == KIND_APPROVAL:
        # The decision itself is the approval's answer and is host-declared, never
        # schema-declared: an approval whose only option were "approve" would not
        # be an approval. The note is what the human adds on top of it.
        return [
            {
                "name": "note",
                "type": "textarea",
                "label": "Reason for this decision",
                "required": False,
                "max_length": MAX_TEXT_CHARS,
            }
        ]
    if kind == KIND_REVIEW_EDIT:
        draft = payload.get("draft")
        return [
            {
                "name": "revision",
                "type": "editor",
                "label": "Reviewed text",
                "required": True,
                "max_length": MAX_TEXT_CHARS,
                "default": draft if isinstance(draft, str) else "",
            }
        ]
    return [_answer_field(payload)]


def _answer_field(payload: Mapping[str, Any]) -> dict[str, Any]:
    response_kind = payload.get("response_kind")
    if not isinstance(response_kind, str):
        # A graph that names its response kind with an object or a list is not
        # describing a question, it is trying to steer the projection. Text is
        # the safe rendering, never the value itself.
        response_kind = ""
    options = _answer_options(payload)
    if response_kind in {"yes_no", "boolean"}:
        return {"name": "answer", "type": "boolean", "label": "Answer", "required": True}
    if response_kind == "choice" and options:
        return {
            "name": "answer",
            "type": "single_choice",
            "label": "Answer",
            "required": True,
            "options": list(options),
        }
    if response_kind == "multi_choice" and options:
        return {
            "name": "answer",
            "type": "multi_choice",
            "label": "Answer",
            "required": True,
            "options": list(options),
        }
    if response_kind == "json":
        return {
            "name": "answer",
            "type": "textarea",
            "label": "Answer",
            "required": True,
            "max_length": MAX_TEXT_CHARS,
        }
    return {
        "name": "answer",
        "type": "text",
        "label": "Answer",
        "required": True,
        "max_length": MAX_TEXT_CHARS,
    }


def _answer_options(payload: Mapping[str, Any]) -> tuple[str, ...]:
    choices = payload.get("choices")
    if not isinstance(choices, Sequence) or isinstance(choices, (str, bytes)):
        return ()
    cleaned = tuple(
        _plain_text(choice)[:MAX_OPTION_CHARS]
        for choice in choices
        if isinstance(choice, str) and choice.strip()
    )
    return cleaned[:MAX_OPTIONS]


def _approval_decisions() -> list[dict[str, Any]]:
    """The fixed approve/reject pair the governed answer contract expects.

    Not schema-declared: the host decides that an approval pause offers these two,
    so a graph author cannot ship an approval whose only option is "approve".
    """
    return [
        {"action": "approve", "label": "Approve", "value": True, "approved": True},
        {"action": "reject", "label": "Reject", "value": False, "approved": False},
    ]


# ─────────────────────────────────────────────────────────────────────────
# Render: accessible, script-free, projection-only
# ─────────────────────────────────────────────────────────────────────────

#: The surface's own sandbox: no scripts, no styles, no images, no network.
#: Taken from the adaptive UI contract so the header-ready CSP is produced by the
#: same reviewed policy object the product's other governed surfaces use.
SURFACE_SANDBOX = SandboxPolicy(script_src=(), style_src=(), img_src=(), connect_src=())


def surface_response_headers() -> dict[str, str]:
    """The transport hardening a rendered surface must be served with.

    Part of the contract rather than each host's invention: the page is a
    single-use projection of one canonical pause, so it is never cacheable (a
    cached surface would outlive the pause it describes and would disclose a
    question to the next reader of that URL), it references no referrer, and it
    is never sniffed into another type. The CSP is the same header-ready string
    the adaptive UI contract produces, duplicated into the document's own meta
    tag by :func:`render_surface_page` so a proxy that drops the header still
    cannot turn the page into an execution surface.
    """
    return {
        "Content-Security-Policy": SURFACE_SANDBOX.to_csp(),
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }


def _esc(value: object) -> str:
    return escape(str(value), quote=True)


def _described_by(field: SurfaceField) -> str:
    ids = [f"{field.name}-help"] if field.help_text else []
    ids.append(f"{field.name}-errors")
    return " ".join(ids)


def _constraint_attributes(field: SurfaceField) -> str:
    """Native constraint attributes for one field, from its parsed bounds."""
    pairs: list[tuple[str, str]] = [("id", field.name), ("name", field.name)]
    if field.type in {"text", "textarea", "editor"}:
        if field.min_length is not None:
            pairs.append(("minlength", str(field.min_length)))
        if field.max_length is not None:
            pairs.append(("maxlength", str(field.max_length)))
    if field.type == "number":
        if field.min_value is not None:
            pairs.append(("min", _esc(field.min_value)))
        if field.max_value is not None:
            pairs.append(("max", _esc(field.max_value)))
    if field.type == "attachment":
        pairs.append(("accept", _esc(", ".join(field.accept))))
        if field.max_count > 1:
            pairs.append(("multiple", "multiple"))
    return " ".join(f'{key}="{value}"' for key, value in pairs)


def _label_html(field: SurfaceField) -> str:
    marker = ' <span aria-hidden="true">*</span>' if field.required else ""
    return f'<label for="{_esc(field.name)}">{_esc(field.label)}{marker}</label>'


def _help_html(field: SurfaceField) -> str:
    if not field.help_text:
        return ""
    return f'<p id="{_esc(field.name)}-help" class="hint">{_esc(field.help_text)}</p>'


def _errors_html(field: SurfaceField, errors: Sequence[str]) -> str:
    if not errors:
        return ""
    items = "".join(f"<li>{_esc(error)}</li>" for error in errors)
    return f'<ul id="{_esc(field.name)}-errors" class="errors" role="alert">{items}</ul>'


def _conditional_marker(surface: InteractionSurface, name: str) -> str:
    rules = [rule for rule in surface.conditions if rule.target_field == name]
    if not rules:
        return ""
    terms = "; ".join(
        f"{rule.source_field} {rule.operator}"
        + (f" {rule.value!r}" if rule.value is not None else "")
        for rule in rules
    )
    return f' data-maistro-conditional="{_esc(terms)}"'


def _control_html(field: SurfaceField, value: Any, errors: Sequence[str], *, required: bool) -> str:
    invalid = ' aria-invalid="true"' if errors else ""
    described = f' aria-describedby="{_esc(_described_by(field))}"'
    mandatory = ' required aria-required="true"' if required else ""
    if field.type in {"single_choice", "multi_choice"}:
        return _choice_html(field, value, invalid=invalid, described=described, required=required)
    if field.type == "boolean":
        return _boolean_html(field, value, invalid=invalid, described=described, required=required)
    if field.type == "attachment":
        return _attachment_html(field, invalid=invalid, described=described, required=required)
    if field.type in {"textarea", "editor"}:
        rows = 12 if field.type == "editor" else 4
        text = _text_value(value, field.default)
        return (
            f'<textarea {_constraint_attributes(field)} rows="{rows}"{invalid}{described}'
            f"{mandatory}>{_esc(text)}</textarea>"
        )
    native = {"number": "number", "text": "text", "attachment": "file"}
    input_type = native.get(field.type, "text")
    shown = _text_value(value, field.default) if value is not None else ""
    return (
        f'<input {_constraint_attributes(field)} type="{input_type}" value="{_esc(shown)}"'
        f"{invalid}{described}{mandatory} />"
    )


def _text_value(value: Any, default: Any) -> str:
    for candidate in (value, default):
        if isinstance(candidate, (str, int, float)):
            return str(candidate)
    return ""


def _choice_html(
    field: SurfaceField, value: Any, *, invalid: str, described: str, required: bool
) -> str:
    selected = (
        {value} if isinstance(value, str) else set(value) if isinstance(value, Sequence) else set()
    )
    input_type = "radio" if field.type == "single_choice" else "checkbox"
    name = field.name if field.type == "single_choice" else f"{field.name}[]"
    mandatory = ' required aria-required="true"' if required else ""
    items = []
    for index, option in enumerate(field.options):
        option_id = f"{field.name}-{index}"
        checked = " checked" if option in selected else ""
        items.append(
            f'<li><input type="{input_type}" id="{_esc(option_id)}" name="{_esc(name)}" '
            f'value="{_esc(option)}"{checked}{described}{mandatory} />'
            f'<label for="{_esc(option_id)}">{_esc(option)}</label></li>'
        )
    return (
        f'<fieldset id="fieldset-{_esc(field.name)}"{invalid}><legend>{_esc(field.label)}</legend>'
        f"<ul>{''.join(items)}</ul></fieldset>"
    )


def _boolean_html(
    field: SurfaceField, value: Any, *, invalid: str, described: str, required: bool
) -> str:
    chosen = _coerce_boolean(value)
    mandatory = ' required aria-required="true"' if required else ""
    items = []
    for suffix, label, truth in (("yes", "Yes", True), ("no", "No", False)):
        option_id = f"{field.name}-{suffix}"
        checked = " checked" if chosen is truth else ""
        items.append(
            f'<li><input type="radio" id="{_esc(option_id)}" name="{_esc(field.name)}" '
            f'value="{suffix}"{checked}{described}{mandatory} />'
            f'<label for="{_esc(option_id)}">{label}</label></li>'
        )
    return (
        f'<fieldset id="fieldset-{_esc(field.name)}"{invalid}><legend>{_esc(field.label)}</legend>'
        f"<ul>{''.join(items)}</ul></fieldset>"
    )


def _attachment_html(field: SurfaceField, *, invalid: str, described: str, required: bool) -> str:
    limit_kib = max(1, field.max_bytes // 1024)
    mandatory = ' required aria-required="true"' if required else ""
    return (
        f'<p id="{_esc(field.name)}-limits" class="hint">Up to {field.max_count} file(s), '
        f"{limit_kib} KiB each. Accepted types: {_esc(', '.join(field.accept))}.</p>"
        f"{_label_html(field)}"
        f'<input {_constraint_attributes(field)} type="file"{invalid}'
        f' aria-describedby="{_esc(f"{_described_by(field)} {field.name}-limits")}"'
        f"{mandatory} />"
    )


def _field_html(
    surface: InteractionSurface,
    field: SurfaceField,
    value: Any,
    errors: Sequence[str],
    *,
    required: bool,
) -> str:
    standalone_label = field.type in {"single_choice", "multi_choice", "boolean", "attachment"}
    return (
        f'<div class="field" data-field="{_esc(field.name)}"'
        f"{_conditional_marker(surface, field.name)}>"
        f"{'' if standalone_label else _label_html(field)}"
        f"{_help_html(field)}{_errors_html(field, errors)}"
        f"{_control_html(field, value, errors, required=required)}</div>"
    )


def _decision_html(surface: InteractionSurface, values: Mapping[str, Any]) -> str:
    if not surface.decisions:
        return ""
    chosen = values.get(DECISION_FIELD)
    items = []
    for decision in surface.decisions:
        option_id = f"decision-{decision.action}"
        checked = " checked" if chosen == decision.action else ""
        items.append(
            f'<li><input type="radio" id="{_esc(option_id)}" name="{DECISION_FIELD}" '
            f'value="{_esc(decision.action)}"{checked} aria-describedby="decision-help" required '
            f'aria-required="true" /><label for="{_esc(option_id)}">{_esc(decision.label)}</label></li>'
        )
    return (
        '<fieldset id="fieldset-decision"><legend>Decision</legend>'
        '<p id="decision-help" class="hint">Select exactly one option.</p>'
        f"<ul>{''.join(items)}</ul></fieldset>"
    )


def _field_descriptor(field: SurfaceField) -> dict[str, Any]:
    return {
        "name": field.name,
        "type": field.type,
        "label": field.label,
        "required": field.required,
        "help_text": field.help_text,
        "options": list(field.options),
        "min_length": field.min_length,
        "max_length": field.max_length,
        "min_value": field.min_value,
        "max_value": field.max_value,
        "accept": list(field.accept),
        "max_bytes": field.max_bytes,
        "max_count": field.max_count,
    }


def _condition_descriptor(rule: SurfaceCondition) -> dict[str, Any]:
    return {
        "if": {"field": rule.source_field, "op": rule.operator, "value": rule.value},
        "then": {
            "field": rule.target_field,
            "visible": rule.visible,
            "required": rule.required,
        },
    }


def _descriptor(
    surface: InteractionSurface, *, form_action: str, shown: Sequence[str]
) -> dict[str, Any]:
    return {
        "schema_version": surface.schema_version,
        "interaction_id": surface.interaction_id,
        "kind": surface.kind,
        "title": surface.title,
        "instructions": surface.instructions,
        "expires_at": surface.expires_at.isoformat() if surface.expires_at else None,
        "fields": [_field_descriptor(field) for field in surface.fields],
        "decisions": [
            {
                "action": item.action,
                "label": item.label,
                "value": item.value,
                "approved": item.approved,
            }
            for item in surface.decisions
        ],
        "conditions": [_condition_descriptor(rule) for rule in surface.conditions],
        "visible_fields": list(shown),
        "submission": {
            "method": "POST",
            "action": form_action,
            "enctype": "multipart/form-data"
            if surface.has_attachments()
            else "application/x-www-form-urlencoded",
        },
        "csp": SURFACE_SANDBOX.to_csp(),
        "provenance": {
            "surface_sha256": surface.source_sha256,
            "schema_version": surface.schema_version,
        },
    }


def render_surface_document(
    surface: InteractionSurface,
    *,
    form_action: str,
    values: Mapping[str, Any] | None = None,
    errors: Mapping[str, Sequence[str]] | None = None,
) -> SurfaceDocument:
    """Project one surface into its descriptor, HTML body, and CSP.

    ``form_action`` is supplied by the host and is the only source of a
    submission target: a surface document has no vocabulary for one. Everything
    rendered is escaped untrusted text; every control is a native form control
    with an explicit label; conditional fields stay in the document marked with
    their rule so the page is complete and operable without scripting.
    """
    if (
        not isinstance(form_action, str)
        or not form_action.strip()
        or _CONTROL_RE.search(form_action)
    ):
        raise _reject(
            "form_action must be a non-empty host-supplied target without control characters"
        )
    answered = dict(values or {})
    failures = dict(errors or {})
    working = _evaluation_view(surface, answered)
    shown = _visible_names(surface, working)
    required = _required_names(surface, working, shown)
    return SurfaceDocument(
        descriptor=_descriptor(surface, form_action=form_action, shown=sorted(shown)),
        body_html=_body_html(
            surface, form_action=form_action, values=answered, failures=failures, required=required
        ),
        csp=SURFACE_SANDBOX.to_csp(),
        surface_sha256=surface.source_sha256,
    )


def _required_names(
    surface: InteractionSurface, values: Mapping[str, Any], shown: frozenset[str] | set[str]
) -> set[str]:
    required = {field.name for field in surface.fields if field.required and field.name in shown}
    for rule in surface.conditions:
        if rule.required is True and rule.target_field in shown and _matches(rule, values):
            required.add(rule.target_field)
    return required


def _body_html(
    surface: InteractionSurface,
    *,
    form_action: str,
    values: Mapping[str, Any],
    failures: Mapping[str, Sequence[str]],
    required: set[str],
) -> str:
    parts = [
        f'<h1 id="surface-title">{_esc(surface.title)}</h1>',
        f'<p id="surface-meta">Interaction <code>{_esc(surface.interaction_id)}</code> — '
        f"{_esc(surface.kind)} (schema v{surface.schema_version})</p>",
    ]
    if surface.instructions:
        parts.append(f'<div id="surface-instructions">{_esc(surface.instructions)}</div>')
    if surface.expires_at is not None:
        parts.append(
            f'<p id="surface-deadline">Respond by {_esc(surface.expires_at.isoformat())}.</p>'
        )
    parts.append(_form_errors_html(failures))
    parts.extend(
        _field_html(
            surface,
            field,
            values.get(field.name),
            tuple(failures.get(field.name, ())),
            required=field.name in required,
        )
        for field in surface.fields
    )
    parts.append(_decision_html(surface, values))
    parts.append(_actions_html(surface))
    enctype = (
        "multipart/form-data" if surface.has_attachments() else "application/x-www-form-urlencoded"
    )
    return (
        f'<form method="post" action="{_esc(form_action)}" enctype="{enctype}">'
        + "".join(parts)
        + "</form>"
    )


def _form_errors_html(failures: Mapping[str, Sequence[str]]) -> str:
    form_errors = tuple(failures.get("__form__", ()))
    if not form_errors:
        return '<div id="form-status" role="alert" aria-live="assertive"></div>'
    items = "".join(f"<li>{_esc(error)}</li>" for error in form_errors)
    return f'<div id="form-status" role="alert" aria-live="assertive"><ul>{items}</ul></div>'


def _actions_html(surface: InteractionSurface) -> str:
    offered = " / ".join(_esc(item.action) for item in surface.decisions)
    note = f" Offered decisions: {offered}." if offered else ""
    return (
        '<div class="actions"><button type="submit">Submit response</button>'
        f'<p id="submit-note" class="hint">Submitting sends only your answers; the '
        f"waiting execution door decides what they mean.{note}</p></div>"
    )


def render_surface_page(
    surface: InteractionSurface,
    *,
    form_action: str,
    language: str = "en",
    values: Mapping[str, Any] | None = None,
    errors: Mapping[str, Sequence[str]] | None = None,
) -> str:
    """The complete standalone document: CSP-pinned, script-free, self-describing.

    This is what the isolated external host serves. The content security policy is
    stated in the document as well as available as a header, so a proxy that drops
    the header still cannot turn the page into an execution surface, and the page
    carries no authentication, signup, or product-navigation affordance: the
    visitor has no account and the interaction does not pretend otherwise.
    """
    document = render_surface_document(
        surface, form_action=form_action, values=values, errors=errors
    )
    lang = language if _TOKEN_RE.match(language) else "en"
    return (
        "<!doctype html>\n"
        f'<html lang="{_esc(lang)}">\n<head>\n<meta charset="utf-8" />\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_esc(document.csp)}" />\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1" />\n'
        f"<title>{_esc(surface.title)}</title>\n</head>\n<body>\n"
        f'<main aria-labelledby="surface-title">\n{document.body_html}\n</main>\n</body>\n</html>'
    )


# ─────────────────────────────────────────────────────────────────────────
# Validate: the server decides what a submission means
# ─────────────────────────────────────────────────────────────────────────


def _matches(rule: SurfaceCondition, values: Mapping[str, Any]) -> bool:
    actual = values.get(rule.source_field)
    exists = _is_filled(actual)
    if rule.operator == "present":
        return exists
    if rule.operator == "absent":
        return not exists
    if rule.operator in {"one_of", "not_one_of"}:
        declared = rule.value if isinstance(rule.value, list) else []
        agreed = actual in declared
        return not agreed if rule.operator == "not_one_of" else agreed
    agreed = actual == rule.value
    return not agreed if rule.operator == "not_equals" else agreed


def _visible_names(surface: InteractionSurface, values: Mapping[str, Any]) -> frozenset[str]:
    """The fields visible under ``values``, given the declarative conditions.

    A field some condition sets ``visible`` for starts hidden and appears only
    while one of those rules holds; no other field is ever hidden. The descriptor
    and the validator share this one function, so what a client can be shown and
    what the server will accept are the same computation.
    """
    governed = {rule.target_field for rule in surface.conditions if rule.visible is not None}
    revealed = _conditional_truths(surface, values)
    return frozenset(
        field.name
        for field in surface.fields
        if field.name not in governed or field.name in revealed
    )


def _conditional_truths(surface: InteractionSurface, values: Mapping[str, Any]) -> set[str]:
    return {
        rule.target_field
        for rule in surface.conditions
        if rule.visible is True and _matches(rule, values)
    }


def _view_text(raw: Any) -> str | None:
    return raw if isinstance(raw, str) else None


def _view_list(raw: Any) -> list[str] | None:
    if not _is_list_like(raw):
        return None
    return [item for item in raw if isinstance(item, str)]


def _view_boolean(raw: Any) -> bool | None:
    return _coerce_boolean(raw)


def _view_number(raw: Any) -> float | int | None:
    return _coerce_number(raw)


def _view_none(raw: Any) -> None:
    del raw
    return None


#: Per-type coercion for the condition-evaluation view only. An attachment has
#: no view value: its bound declaration is produced by the per-field pass.
_VIEW_COERCERS: Mapping[str, Any] = {
    "boolean": _view_boolean,
    "number": _view_number,
    "text": _view_text,
    "textarea": _view_text,
    "editor": _view_text,
    "single_choice": _view_text,
    "multi_choice": _view_list,
    "attachment": _view_none,
}


def _normalized_view(surface: InteractionSurface, submitted: Mapping[str, Any]) -> dict[str, Any]:
    """A best-effort view over declared input, for condition evaluation.

    Only declared fields are read, coerced where the coercion is unambiguous, so
    a condition evaluates over what the visitor actually said rather than over a
    string form of it. Values that do not coerce simply stay unseen; the per-field
    pass reports them.
    """
    view: dict[str, Any] = {}
    for field in surface.fields:
        if field.name not in submitted:
            continue
        coerced = _VIEW_COERCERS[field.type](submitted[field.name])
        if coerced is not None:
            view[field.name] = coerced
    return view


def _evaluation_view(surface: InteractionSurface, values: Mapping[str, Any]) -> dict[str, Any]:
    """The declared-input view conditions are evaluated over, decision included."""
    working = _normalized_view(surface, values)
    chosen = values.get(DECISION_FIELD)
    if isinstance(chosen, str):
        working[DECISION_FIELD] = chosen
    return working


def _is_filled(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return value is not None
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (Sequence, Mapping)):
        return bool(value)
    return True


def _coerce_boolean(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "on", "yes", "y", "1"}:
            return True
        if lowered in {"false", "off", "no", "n", "0", ""}:
            return False
    return None


def _coerce_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def validate_response(
    surface: InteractionSurface, submitted: Mapping[str, Any]
) -> ValidatedResponse:
    """Normalize and accept or refuse a submission against one surface.

    Refusals are total — nothing is partially accepted. Keys the surface never
    declared are refused rather than ignored (a client cannot add an input),
    canonical answer keys are refused as authority smuggling, and every value is
    re-checked against the parsed bounds, with conditional visibility and
    requirement evaluated here from the submitted values rather than from
    anything the client claims it was shown. Answers to questions the surface did
    not ask (hidden by its own conditions) are dropped, recorded, and never
    believed.
    """
    _reject_authority_keys(submitted, surface=surface)
    errors: list[str] = []
    declared = {field.name for field in surface.fields}
    unknown = sorted(set(submitted) - declared - {DECISION_FIELD})
    if unknown:
        errors.append(f"undeclared input: {unknown}")
    decision = _validated_decision(surface, submitted, errors)
    working = _evaluation_view(surface, submitted)
    shown = _visible_names(surface, working)
    values, attachments, ignored, field_errors = _collect_fields(surface, submitted, shown)
    errors.extend(field_errors)
    for name in sorted(_required_names(surface, working, shown)):
        if name not in values and not _is_filled(submitted.get(name)):
            errors.append(f"{name} is required")
    if errors:
        raise ResponseRejected(errors)
    return ValidatedResponse(
        values=values,
        visible_fields=tuple(sorted(shown)),
        attachments=tuple(attachments),
        decision=decision,
        ignored_fields=tuple(ignored),
    )


def _collect_fields(
    surface: InteractionSurface, submitted: Mapping[str, Any], shown: frozenset[str]
) -> tuple[dict[str, Any], list[AttachmentDeclaration], list[str], list[str]]:
    """Validate every declared field the visitor answered, and collect the result.

    A field the surface's own conditions hide is not silently accepted: its value
    is dropped and recorded, so a submission cannot answer a question that was
    never asked while the page still works with scripting turned off.
    """
    values: dict[str, Any] = {}
    attachments: list[AttachmentDeclaration] = []
    ignored: list[str] = []
    errors: list[str] = []
    for field in surface.fields:
        if field.name not in submitted:
            continue
        if field.name not in shown:
            ignored.append(field.name)
            continue
        value, field_attachments, field_errors = _validate_field(field, submitted[field.name])
        errors.extend(field_errors)
        if value is not None:
            values[field.name] = value
        attachments.extend(field_attachments)
    return values, attachments, ignored, errors


def _reject_authority_keys(submitted: Mapping[str, Any], *, surface: InteractionSurface) -> None:
    smuggled = sorted((set(submitted) & RESERVED_ANSWER_KEYS) | (set(submitted) & FORBIDDEN_KEYS))
    if smuggled:
        raise ClientAuthorityRejected(
            f"submission carries canonical or authority keys {smuggled}; this surface "
            f"declares {[field.name for field in surface.fields]}"
        )


def _validated_decision(
    surface: InteractionSurface, submitted: Mapping[str, Any], errors: list[str]
) -> SurfaceDecision | None:
    chosen = submitted.get(DECISION_FIELD)
    if not surface.decisions:
        if chosen is not None:
            errors.append(f"{DECISION_FIELD} is not part of this surface")
        return None
    if not isinstance(chosen, str):
        errors.append(f"{DECISION_FIELD} must name one of the offered decisions")
        return None
    decision = surface.decision(chosen)
    if decision is None:
        errors.append(f"{DECISION_FIELD} {chosen!r} is not an offered decision")
    return decision


def _validate_boolean_field(field: SurfaceField, raw: Any) -> tuple[Any, tuple[()], list[str]]:
    value = _coerce_boolean(raw)
    if value is None:
        return None, (), [f"{field.name} must be yes or no"]
    return value, (), []


def _validate_text_field(field: SurfaceField, raw: Any) -> tuple[Any, tuple[()], list[str]]:
    if not isinstance(raw, str):
        return None, (), [f"{field.name} must be text"]
    if field.type == "text" and _CONTROL_RE.search(raw):
        return None, (), [f"{field.name} contains control characters"]
    errors = _length_errors(field, raw)
    return (None if errors else raw), (), errors


def _validate_single_choice(field: SurfaceField, raw: Any) -> tuple[Any, tuple[()], list[str]]:
    if not isinstance(raw, str) or raw not in field.options:
        return None, (), [f"{field.name} must be one of {list(field.options)}"]
    return raw, (), []


def _validate_multi_choice(field: SurfaceField, raw: Any) -> tuple[Any, tuple[()], list[str]]:
    if not _is_list_like(raw):
        return None, (), [f"{field.name} must be a list of the offered options"]
    items = list(raw)
    for item in items:
        if not isinstance(item, str) or item not in field.options:
            return None, (), [f"{field.name} includes an option that was not offered"]
    if len(set(items)) != len(items):
        return None, (), [f"{field.name} repeats an option"]
    return items, (), []


def _validate_field(
    field: SurfaceField, raw: Any
) -> tuple[Any, tuple[AttachmentDeclaration, ...], list[str]]:
    """Dispatch to the one validator for this field's declared type.

    The table is total over :data:`FIELD_TYPES`, which the parser is the only
    producer of: an unknown type cannot reach here.
    """
    if not _is_filled(raw):
        return None, (), []
    validated: tuple[Any, tuple[AttachmentDeclaration, ...], list[str]]
    validated = _FIELD_VALIDATORS[field.type](field, raw)
    return validated


def _length_errors(field: SurfaceField, value: str) -> list[str]:
    errors: list[str] = []
    if field.min_length is not None and len(value) < field.min_length:
        errors.append(f"{field.name} must be at least {field.min_length} characters")
    if field.max_length is not None and len(value) > field.max_length:
        errors.append(f"{field.name} must be at most {field.max_length} characters")
    return errors


def _number_bound_error(field: SurfaceField, value: float) -> str | None:
    if field.min_value is not None and value < field.min_value:
        return f"{field.name} must be at least {field.min_value}"
    if field.max_value is not None and value > field.max_value:
        return f"{field.name} must be at most {field.max_value}"
    return None


def _validate_number(field: SurfaceField, raw: Any) -> tuple[Any, tuple[()], list[str]]:
    value = _coerce_number(raw)
    if value is None:
        return None, (), [f"{field.name} must be a number"]
    if value != value or value in (float("inf"), float("-inf")):
        return None, (), [f"{field.name} must be finite"]
    bound = _number_bound_error(field, value)
    if bound is not None:
        return None, (), [bound]
    if isinstance(raw, int):
        return raw, (), []
    return (int(value) if value.is_integer() else value), (), []


def _validate_attachments(
    field: SurfaceField, raw: Any
) -> tuple[Any, tuple[AttachmentDeclaration, ...], list[str]]:
    declared = list(raw) if _is_list_like(raw) else [raw]
    if len(declared) > field.max_count:
        return None, (), [f"{field.name} accepts at most {field.max_count} file(s)"]
    attachments: list[AttachmentDeclaration] = []
    for entry in declared:
        try:
            attachments.append(_guard_declaration(field, entry))
        except ExternalSurfaceError as exc:
            return None, (), [str(exc)]
    return None, tuple(attachments), []


#: One validator per declared input type. The table is the whole dispatch: a type
#: with no entry cannot exist here, because the parser's vocabulary is closed.
_FIELD_VALIDATORS: Mapping[str, Any] = {
    "attachment": _validate_attachments,
    "boolean": _validate_boolean_field,
    "number": _validate_number,
    "single_choice": _validate_single_choice,
    "multi_choice": _validate_multi_choice,
    "text": _validate_text_field,
    "textarea": _validate_text_field,
    "editor": _validate_text_field,
}


# ─────────────────────────────────────────────────────────────────────────
# Uploads: bounded before any byte is read
# ─────────────────────────────────────────────────────────────────────────

_MEDIA_SUFFIXES: Mapping[str, frozenset[str]] = {
    "image/png": frozenset({"png"}),
    "image/jpeg": frozenset({"jpg", "jpeg"}),
    "image/gif": frozenset({"gif"}),
    "image/webp": frozenset({"webp"}),
    "application/pdf": frozenset({"pdf"}),
    "application/json": frozenset({"json"}),
    "text/plain": frozenset({"txt", "log"}),
    "text/csv": frozenset({"csv"}),
    "text/markdown": frozenset({"md", "markdown"}),
    "audio/mpeg": frozenset({"mp3"}),
    "audio/wav": frozenset({"wav"}),
    "video/mp4": frozenset({"mp4"}),
}


def guard_attachment(
    surface: InteractionSurface, field_name: str, declaration: Any
) -> AttachmentDeclaration:
    """Bound one declared upload on a named attachment field, bytes and all.

    Public because a host that streams an upload needs the same bound outside the
    submission path. The rule is the same as inside :func:`validate_response`: the
    declaration is checked, the payload never touched.
    """
    field = surface.field(field_name)
    if field is None or field.type != "attachment":
        raise UploadRejected(f"{field_name!r} is not an attachment field of this surface")
    return _guard_declaration(field, declaration)


def _guard_declaration(field: SurfaceField, declaration: Any) -> AttachmentDeclaration:
    payload = _as_mapping(declaration)
    unknown = sorted(set(payload) - {"filename", "content_type", "size", "sha256"})
    if unknown:
        raise UploadRejected(f"upload declaration carries undeclared keys {unknown}")
    filename = _clean_filename(payload.get("filename"))
    content_type = _clean_media_type(payload.get("content_type"), field)
    size = _clean_size(payload.get("size"), field)
    digest = payload.get("sha256")
    if not isinstance(digest, str) or _HEX64_RE.fullmatch(digest) is None:
        raise UploadRejected("upload sha256 must be a lowercase 64-hex digest")
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix and not _suffix_agrees(suffix, content_type):
        raise UploadRejected(
            f"upload {filename!r} claims {content_type!r}, which its extension contradicts"
        )
    return AttachmentDeclaration(
        field=field.name, filename=filename, content_type=content_type, size=size, sha256=digest
    )


def _as_mapping(declaration: Any) -> Mapping[str, Any]:
    if isinstance(declaration, AttachmentDeclaration):
        return {
            "filename": declaration.filename,
            "content_type": declaration.content_type,
            "size": declaration.size,
            "sha256": declaration.sha256,
        }
    if isinstance(declaration, Mapping):
        return declaration
    raise UploadRejected("an upload must be a declaration object")


def _clean_filename(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise UploadRejected("upload filename must be a non-empty string")
    if len(value) > MAX_FILENAME_CHARS:
        raise UploadRejected(f"upload filename exceeds {MAX_FILENAME_CHARS} characters")
    if _CONTROL_RE.search(value) or "/" in value or "\\" in value or ".." in value:
        raise UploadRejected("upload filename must not carry a path or control characters")
    suffixes = [part.lower() for part in value.split(".")[1:]]
    dangerous = sorted(set(suffixes) & DANGEROUS_SUFFIXES)
    if dangerous:
        raise UploadRejected(f"upload filename embeds a dangerous extension {dangerous}")
    return value


def _suffix_agrees(suffix: str, content_type: str) -> bool:
    allowed = _MEDIA_SUFFIXES.get(content_type)
    return True if allowed is None else suffix in allowed


def _clean_media_type(value: object, field: SurfaceField) -> str:
    if not isinstance(value, str):
        raise UploadRejected("upload content_type must be a media type string")
    media_type = value.split(";", 1)[0].strip().lower()
    if media_type not in SAFE_MEDIA_TYPES:
        raise UploadRejected(f"upload media type {media_type!r} is not acceptable here")
    if media_type not in field.accept:
        raise UploadRejected(
            f"upload media type {media_type!r} is outside this surface's declared accept list"
        )
    return media_type


def _clean_size(value: object, field: SurfaceField) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise UploadRejected("upload size must be a positive byte count")
    if value > field.max_bytes:
        raise UploadRejected(f"upload exceeds the declared limit of {field.max_bytes} bytes")
    return value


# ─────────────────────────────────────────────────────────────────────────
# Resolve: a governed call on an existing seam, from the host's snapshot
# ─────────────────────────────────────────────────────────────────────────


def resolve_submission(
    surface: InteractionSurface,
    response: ValidatedResponse,
    *,
    intent: str,
    run_id: str,
    node_id: str,
    principal: str,
    approval_request_id: str | None = None,
) -> ExternalSubmissionCall:
    """Resolve an accepted response into the governed call that carries it.

    Nothing is executed here and nothing is decided: the canonical path
    parameters come from the caller's host-side values, the seam comes from the
    closed governed table, and a withdrawal sends no answer body at all. The
    server-held approval receipt is included only when the host supplies it, so
    payload binding survives the external door without the client ever holding
    it. A client cannot forge any of this, which is exactly what "no client-side
    authority" has to mean on this path.
    """
    if intent not in SURFACE_INTENTS:
        raise SurfaceSchemaRejected(
            f"intent {intent!r} is not a governed seam an external surface may use; allowed: "
            f"{sorted(SURFACE_INTENTS)}"
        )
    if not principal.strip():
        raise SurfaceSchemaRejected(
            "principal is required: every external submission is attributed"
        )
    route = GOVERNED_ROUTES[intent]
    state: Mapping[str, Any] = {"run": {"run_id": run_id}, "node_run": {"node_id": node_id}}
    path = route.resolved_path(state)
    if path is None:
        raise SurfaceSchemaRejected("the canonical target is incomplete; nothing was resolved")
    body: dict[str, Any] = {}
    if intent == "answer_hitl":
        body = _submission_body(surface, response, approval_request_id=approval_request_id)
    return ExternalSubmissionCall(
        intent=intent,
        method=route.method,
        path=path,
        body=body,
        principal=principal,
        permissions_required=route.required_permissions,
        surface_sha256=surface.source_sha256,
    )


def _submission_body(
    surface: InteractionSurface,
    response: ValidatedResponse,
    *,
    approval_request_id: str | None,
) -> dict[str, Any]:
    """The answer payload a governed seam receives, and nothing else.

    An approval states its boolean under the key the existing durable-approval
    answer contract requires, plus the action token the surface chose; every
    other kind carries its answers and, when it offered decisions, the chosen
    decision's value. The approval receipt rides along only when the host supplies
    it, so payload binding survives the external door without the visitor ever
    holding the receipt.
    """
    body: dict[str, Any] = dict(response.values)
    decision = response.decision
    if decision is not None:
        body[DECISION_FIELD] = decision.action if surface.kind == KIND_APPROVAL else decision.value
        if surface.kind == KIND_APPROVAL:
            body["approved"] = decision.approved
    if response.attachments:
        body["attachments"] = [
            {
                "field": item.field,
                "filename": item.filename,
                "content_type": item.content_type,
                "size": item.size,
                "sha256": item.sha256,
            }
            for item in response.attachments
        ]
    if approval_request_id:
        body["expected_approval_request_id"] = approval_request_id
    return body
