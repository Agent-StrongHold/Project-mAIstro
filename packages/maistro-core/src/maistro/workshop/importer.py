"""Workspace template ("pattern") import (#2861).

A template arrives as canonical JSON bytes and either becomes governed state
or is refused with the reason attached — an import that cannot be governed is
never admitted. The validation order is the honesty order:

1. **Envelope.** UTF-8 JSON *or safe YAML* object, ``schema_version`` equal to
   the one this contract serializes, no unknown keys (an ignored key is a
   permission or a constraint the operator never saw — the manifest pipeline's
   rule, reused). YAML is held to what JSON could carry: no aliases (cyclic
   ones included), no explicit tags, no duplicate keys, no non-finite numbers
   or timestamps — and both formats normalize to the same canonical document
   bytes, hence the same digest.
2. **Template shape.** Pydantic models with ``extra="forbid"``: ids, semver,
   closed host/resource vocabularies, bounded layout. A carried
   ``run_graph_document`` is re-validated by the canonical graph layer's own
   ``GraphTemplate`` model — never a parallel graph implementation.
3. **Registry.** Every widget id the template names — worksurfaces and layout
   defaults alike — must resolve against the populated registry. Missing ids
   are an honest refusal naming them, never a silent drop: a pattern the
   host cannot render is not stored as if it imported cleanly.
4. **Persistence.** The template is stored, and its layout defaults are
   materialized into the workspace's Home composition through the runtime —
   the same write path a user save takes, revision-checked and read back.

The canonical serializer at the bottom of this module is the one byte-stable
form of a template document; the exporter reuses it so an import/export round
trip does not drift.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

import yaml

from maistro.graph.definitions import GraphTemplate
from maistro.protocols.workshop import CompositionRuntime, WidgetRegistry, WorkspaceTemplateStore
from maistro.workshop.model import (
    SCHEMA_VERSION,
    CompositionScope,
    ImportResult,
    TemplateRejected,
    WorkspaceTemplate,
)

_ALLOWED_DOCUMENT_KEYS = frozenset({"schema_version", "template"})
MAX_DOCUMENT_BYTES = 2**20
MAX_DOCUMENT_DEPTH = 64


def _check_document_bounds(document: bytes) -> None:
    if len(document) > MAX_DOCUMENT_BYTES:
        raise TemplateRejected("template document too large")
    # Bound nesting before invoking the recursive JSON decoder. Structural bytes
    # inside strings (including escaped quotes/backslashes) are not containers.
    depth = 0
    container_delta = {91: 1, 123: 1, 93: -1, 125: -1}  # [ { ] }
    in_string = False
    escaped = False
    for byte in document:
        if in_string:
            if escaped:
                escaped = False
            elif byte == 92:  # backslash
                escaped = True
            elif byte == 34:  # quote
                in_string = False
        elif byte == 34:
            in_string = True
        else:
            depth += container_delta.get(byte, 0)
            if depth > MAX_DOCUMENT_DEPTH:
                raise TemplateRejected("template document too deep")


def _unique_document_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TemplateRejected(f"duplicate template document key: {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise TemplateRejected(f"non-finite JSON number: {value}")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise TemplateRejected(f"non-finite JSON number: {value}")
    return number


class WorkspaceTemplateImporter:
    """Reference implementation of the ``WorkspaceImporter`` protocol."""

    def __init__(
        self,
        template_store: WorkspaceTemplateStore,
        runtime: CompositionRuntime,
        registry: WidgetRegistry,
    ) -> None:
        self._template_store = template_store
        self._runtime = runtime
        self._registry = registry

    async def import_workspace(self, document: bytes, *, workspace_id: str) -> ImportResult:
        template = parse_template_document(document)
        missing = await self._ungoverned_widget_ids(template)
        if missing:
            raise TemplateRejected(
                "template names widget ids the registry does not govern: "
                + ", ".join(sorted(missing))
                + " — mount the package that declares them and retry"
            )
        await self._template_store.save_template(template)
        scope = CompositionScope(host="home", workspace_id=workspace_id)
        record = await self._runtime.save_composition(scope, template.layout_defaults)
        return ImportResult(
            template_id=template.template_id,
            template_version=template.version,
            workspace_id=workspace_id,
            scope=scope,
            revision=record.revision,
        )

    async def _ungoverned_widget_ids(self, template: WorkspaceTemplate) -> set[str]:
        missing: set[str] = set()
        for surface in template.worksurfaces:
            for widget_id in surface.widgets:
                if not await self._governs(widget_id):
                    missing.add(widget_id)
        for region in template.layout_defaults.regions:
            if not await self._governs(region.widget_id, host="home"):
                missing.add(region.widget_id)
        return missing

    async def _governs(self, widget_id: str, *, host: str | None = None) -> bool:
        resolution = await self._registry.resolve(widget_id, host=host)
        return resolution.available


def parse_template_document(document: bytes) -> WorkspaceTemplate:
    """Decode and validate canonical template bytes into the typed model.

    The envelope accepts canonical JSON or safe YAML and both normalize to the
    same ``WorkspaceTemplate`` — the same canonical document bytes, therefore
    the same :func:`template_document_digest`, whichever format arrived.
    """
    _check_document_bounds(document)
    text = _decode_utf8(document)
    return _validated_template(_parse_envelope_text(text))


def _decode_utf8(document: bytes) -> str:
    try:
        return document.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TemplateRejected(f"not valid UTF-8 JSON: {exc}") from exc


def _parse_envelope_text(text: str) -> Any:
    """Parse the envelope text as strict JSON, else as safe YAML.

    A refusal raised by a JSON hook (duplicate keys, non-finite constants,
    float overflow) is the document's typed refusal and is not rescued by a
    YAML re-read: where the same bytes would parse as YAML at all, YAML's own
    guards refuse the same content. Only genuine JSON *syntax* failure falls
    through to the YAML path.
    """
    try:
        return json.loads(
            text,
            object_pairs_hook=_unique_document_keys,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except ValueError as json_error:
        return _parse_yaml_envelope(text, json_error)


def _parse_yaml_envelope(text: str, json_error: ValueError) -> Any:
    """Parse safe YAML only: no aliases, no explicit tags, JSON values only."""
    try:
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.AliasEvent) or getattr(event, "tag", None) is not None:
                raise TemplateRejected("YAML aliases and explicit tags are not supported")
        _check_yaml_node(yaml.compose(text, Loader=yaml.SafeLoader))
        raw: Any = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError) as exc:
        raise TemplateRejected(f"not valid UTF-8 JSON or safe YAML: {json_error}; {exc}") from exc
    try:
        json.dumps(raw, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise TemplateRejected(f"YAML value is not JSON-safe: {exc}") from exc
    return raw


def _check_yaml_node(node: yaml.Node | None, depth: int = 0) -> None:
    """Bound depth and refuse non-string or duplicate mapping keys pre-construction."""
    if node is None or isinstance(node, yaml.ScalarNode):
        return
    depth += 1
    if depth > MAX_DOCUMENT_DEPTH:
        raise TemplateRejected("template document too deep")
    if isinstance(node, yaml.MappingNode):
        seen: set[str] = set()
        for key_node, value_node in node.value:
            if not isinstance(key_node, yaml.ScalarNode) or key_node.tag != "tag:yaml.org,2002:str":
                raise TemplateRejected("invalid template document key")
            if key_node.value in seen:
                raise TemplateRejected(f"duplicate template document key: {key_node.value!r}")
            seen.add(key_node.value)
            _check_yaml_node(value_node, depth)
        return
    for item in node.value:
        _check_yaml_node(item, depth)


def _validated_template(parsed: Any) -> WorkspaceTemplate:
    if not isinstance(parsed, dict):
        raise TemplateRejected("top-level template document must be an object")
    unknown = sorted(set(parsed) - _ALLOWED_DOCUMENT_KEYS)
    if unknown:
        raise TemplateRejected(f"unknown template document keys: {unknown}")
    if "schema_version" not in parsed or "template" not in parsed:
        raise TemplateRejected("template document requires schema_version and template")
    schema_version = parsed["schema_version"]
    if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
        raise TemplateRejected(f"unsupported template schema_version: {schema_version!r}")
    try:
        template = WorkspaceTemplate.model_validate(parsed["template"])
        _validate_run_graph_document(template)
    except ValueError as exc:
        raise TemplateRejected(str(exc)) from exc
    return template


def _validate_run_graph_document(template: WorkspaceTemplate) -> None:
    """Validate the carried graph document through the canonical graph layer.

    Edge integrity, closed vocabularies and the runtime-state exclusion come
    from ``GraphTemplate``'s own validator, never a parallel graph
    implementation: the executing authority stays the canonical
    ``Goal -> Graph -> Run -> NodeRun -> Attempt`` chain, and a graph document
    that cannot be governed is refused before any store is written.
    """
    if template.run_graph_document is None:
        return
    try:
        GraphTemplate.model_validate(template.run_graph_document)
    except ValueError as exc:
        raise TemplateRejected(
            f"run_graph_document is not a canonical graph template: {exc}"
        ) from exc


def canonical_document_bytes(template: WorkspaceTemplate) -> bytes:
    """The one byte-stable serialization of a template document.

    Sorted keys and compact separators: the same template always serializes to
    the same bytes, which is what makes an import/export round trip checkable
    by equality rather than by re-parse.
    """
    document = {"schema_version": SCHEMA_VERSION, "template": template.model_dump()}
    return json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


def template_document_digest(template: WorkspaceTemplate) -> str:
    """The canonical digest both interchange formats normalize to.

    A JSON document and a safe YAML document carrying the same template
    validate to the same ``WorkspaceTemplate`` and therefore share this
    digest — the identity a repeated interchange (and, later, an install
    receipt) is keyed by.
    """
    return hashlib.sha256(canonical_document_bytes(template)).hexdigest()


__all__ = [
    "WorkspaceTemplateImporter",
    "canonical_document_bytes",
    "parse_template_document",
    "template_document_digest",
]
