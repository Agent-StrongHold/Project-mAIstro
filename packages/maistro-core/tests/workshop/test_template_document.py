"""Strict interchange regressions through the existing Workshop consumer (#3151)."""

from __future__ import annotations

import asyncio
import json
import textwrap
from typing import Any

import pytest
import yaml

from maistro.graph.definitions import GraphTemplate
from maistro.workshop.importer import (
    MAX_DOCUMENT_BYTES,
    MAX_DOCUMENT_DEPTH,
    WorkspaceTemplateImporter,
    canonical_document_bytes,
    parse_template_document,
    template_document_digest,
)
from maistro.workshop.model import (
    CompositionLayout,
    CompositionScope,
    ImportResult,
    TemplateRejected,
    WorkspaceTemplate,
)
from maistro.workshop.registry import InMemoryWidgetRegistry
from maistro.workshop.runtime import WorkshopCompositionRuntime
from maistro.workshop.stores import InMemoryWorkspaceLayoutStore, InMemoryWorkspaceTemplateStore


def _document(*, version: bytes = b"1", seed: bytes = b"{}") -> bytes:
    return (
        b'{"schema_version":'
        + version
        + b',"template":{"template_id":"portable","name":"Portable","version":"1.2.3",'
        + b'"seed_data":'
        + seed
        + b"}}"
    )


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        (
            _document().replace(
                b'{"schema_version":1', b'{"schema_version":999,"schema_version":1'
            ),
            "duplicate",
        ),
        (
            _document().replace(b'"name":"Portable"', b'"name":"Other","name":"Portable"'),
            "duplicate",
        ),
        (_document(seed=b'{"nested":{"x":1,"x":2}}'), "duplicate"),
        *[
            (_document(version=value), "schema_version")
            for value in (b"1.0", b"true", b'"1"', b"null", b"999")
        ],
        *[
            (_document(seed=b'{"number":' + value + b"}"), "non-finite")
            for value in (b"NaN", b"Infinity", b"-Infinity", b"1e999", b"-1e999")
        ],
        (_document().replace(b'{"schema_version"', b'{"extra":0,"schema_version"'), "unknown"),
        (_document().replace(b'"template_id"', b'"extra":0,"template_id"'), "extra"),
        (b"\xff", "UTF-8 JSON"),
        (_document()[:-1], "UTF-8 JSON"),
    ],
)
def test_invalid_interchange_preserves_catalog_and_home(document: bytes, reason: str) -> None:
    async def scenario() -> None:
        templates = InMemoryWorkspaceTemplateStore()
        layouts = InMemoryWorkspaceLayoutStore()
        registry = InMemoryWidgetRegistry()
        importer = WorkspaceTemplateImporter(
            templates, WorkshopCompositionRuntime(layouts, registry), registry
        )
        existing = WorkspaceTemplate(template_id="portable", name="Existing", version="1.2.3")
        await templates.save_template(existing)
        scope = CompositionScope(host="home", workspace_id="ws")
        before = await layouts.save_layout(scope, CompositionLayout())
        with pytest.raises(TemplateRejected, match=reason):
            await importer.import_workspace(document, workspace_id="ws")
        assert await templates.list_templates() == [existing]
        assert await layouts.load_layout(scope) == before

    asyncio.run(scenario())


def test_document_size_limit_includes_whitespace_and_accepts_boundary() -> None:
    from maistro.workshop.importer import MAX_DOCUMENT_BYTES

    document = _document()
    padded = document + b" " * (MAX_DOCUMENT_BYTES - len(document))
    assert parse_template_document(padded).template_id == "portable"
    with pytest.raises(TemplateRejected, match="too large"):
        parse_template_document(padded + b" ")


def test_depth_limit_counts_objects_and_arrays_before_decoding() -> None:
    from maistro.workshop.importer import MAX_DOCUMENT_DEPTH

    # Envelope, template and seed_data use three container levels.
    depth = MAX_DOCUMENT_DEPTH - 3
    seed = b'{"nested":' + b"[" * depth + b"0" + b"]" * depth + b"}"
    assert parse_template_document(_document(seed=seed)).seed_data
    for opening, closing in ((b"[", b"]"), (b'{"x":', b"}")):
        nested = opening * (depth + 1) + b"0" + closing * (depth + 1)
        with pytest.raises(TemplateRejected, match="too deep"):
            parse_template_document(_document(seed=b'{"nested":' + nested + b"}"))
    with pytest.raises(TemplateRejected, match="too deep"):
        parse_template_document(b"[" * 2000 + b"0" + b"]" * 2000)


def test_structure_characters_in_escaped_strings_do_not_count_as_depth() -> None:
    text = '[{"quoted": "\\"' * 100
    seed = json.dumps({"text": text, "finite": 1.25, "unicode": "fern 🌿"}).encode()
    template = parse_template_document(_document(seed=seed))
    assert template.seed_data["text"] == text
    canonical = canonical_document_bytes(template)
    assert canonical_document_bytes(parse_template_document(canonical)) == canonical
    assert template.version == "1.2.3"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_canonical_serializer_refuses_nonfinite_model_data(value: float) -> None:
    template = WorkspaceTemplate(
        template_id="portable", name="Portable", version="1.2.3", seed_data={"value": value}
    )
    with pytest.raises(ValueError, match="JSON"):
        canonical_document_bytes(template)


# ---------------------------------------------------------------------------
# Safe YAML envelope — one closed envelope, one canonical digest (#3151)
# ---------------------------------------------------------------------------

_YAML_DOC = (
    "schema_version: 1\ntemplate:\n  template_id: portable\n  name: Portable\n  version: 1.2.3\n"
)


def _consumer() -> tuple[
    WorkspaceTemplateImporter,
    InMemoryWorkspaceTemplateStore,
    InMemoryWorkspaceLayoutStore,
]:
    templates = InMemoryWorkspaceTemplateStore()
    layouts = InMemoryWorkspaceLayoutStore()
    registry = InMemoryWidgetRegistry()
    importer = WorkspaceTemplateImporter(
        templates, WorkshopCompositionRuntime(layouts, registry), registry
    )
    return importer, templates, layouts


@pytest.mark.parametrize("document", [_document(), _YAML_DOC.encode()], ids=["json", "yaml"])
def test_interchange_formats_import_identically(document: bytes) -> None:
    importer, _templates, _layouts = _consumer()
    result = asyncio.run(importer.import_workspace(document, workspace_id="ws"))
    assert result == ImportResult(
        template_id="portable",
        template_version="1.2.3",
        workspace_id="ws",
        scope=CompositionScope(host="home", workspace_id="ws"),
        revision=1,
    )


@pytest.mark.parametrize(
    "yaml_text",
    [
        _YAML_DOC,
        _YAML_DOC.replace("template_id: portable", 'template_id: "portable"'),
        "{schema_version: 1, template: {template_id: portable, name: Portable, version: 1.2.3}}\n",
        "template:\n  name: Portable\n  version: 1.2.3\n  template_id: portable\nschema_version: 1\n",
    ],
    ids=["block", "quoted", "flow", "reordered"],
)
def test_yaml_normalizes_to_the_json_canonical_digest(yaml_text: str) -> None:
    json_template = parse_template_document(_document())
    yaml_template = parse_template_document(yaml_text.encode())
    assert canonical_document_bytes(yaml_template) == canonical_document_bytes(json_template)
    assert template_document_digest(yaml_template) == template_document_digest(json_template)


def test_digest_distinguishes_different_templates() -> None:
    upgraded = parse_template_document(
        _document().replace(b'"version":"1.2.3"', b'"version":"2.0.0"')
    )
    assert template_document_digest(upgraded) != template_document_digest(
        parse_template_document(_document())
    )


@pytest.mark.parametrize(
    ("yaml_text", "reason"),
    [
        (
            _YAML_DOC.replace("  name: Portable\n", "  name: Portable\n  name: Other\n"),
            "duplicate",
        ),
        (
            "{schema_version: 1, schema_version: 2, template:"
            " {template_id: t, name: N, version: 1.2.3}}\n",
            "duplicate",
        ),
        (
            _YAML_DOC + "  seed_data: !!python/object/apply:os.system ['echo hi']\n",
            "not supported",
        ),
        (
            _YAML_DOC.replace("  template_id: portable", "  template_id: !!str portable"),
            "not supported",
        ),
        (
            "schema_version: 1\ntemplate:\n  template_id: *missing\n  name: N\n  version: 1.2.3\n",
            "not supported",
        ),
        (
            "schema_version: 1\ntemplate:\n  template_id: &t portable\n  name: *t\n  version: 1.2.3\n",
            "not supported",
        ),
        (_YAML_DOC + "  seed_data: {x: .nan}\n", "not JSON-safe"),
        (_YAML_DOC + "  seed_data: {x: .inf}\n", "not JSON-safe"),
        (_YAML_DOC + "  seed_data: {day: 2026-12-25}\n", "not JSON-safe"),
        (
            "---\n"
            + _YAML_DOC
            + "---\nschema_version: 1\ntemplate:\n  template_id: t\n  name: N\n  version: 1.2.3\n",
            "safe YAML",
        ),
        ("just a scalar\n", "top-level"),
        ("- a\n- b\n", "top-level"),
        ("", "top-level"),
        (
            "1: x\n" + _YAML_DOC,
            "invalid template document key",
        ),
        (
            _YAML_DOC.replace("schema_version: 1", "schema_version: 1.0"),
            "schema_version",
        ),
        (
            _YAML_DOC.replace("schema_version: 1", "schema_version: true"),
            "schema_version",
        ),
        (_YAML_DOC + "extra: 1\n", "unknown"),
        (
            _YAML_DOC.replace("  version: 1.2.3\n", "  version: 1.2.3\n  extra: 1\n"),
            "extra",
        ),
    ],
)
def test_unsafe_yaml_refused(yaml_text: str, reason: str) -> None:
    with pytest.raises(TemplateRejected, match=reason):
        parse_template_document(yaml_text.encode())


def test_unsafe_yaml_import_preserves_catalog_and_home() -> None:
    async def scenario() -> None:
        document = (
            _YAML_DOC + "  seed_data: !!python/object/apply:os.system ['echo hi']\n"
        ).encode()
        importer, templates, layouts = _consumer()
        existing = WorkspaceTemplate(template_id="portable", name="Existing", version="1.2.3")
        await templates.save_template(existing)
        scope = CompositionScope(host="home", workspace_id="ws")
        before = await layouts.save_layout(scope, CompositionLayout())
        with pytest.raises(TemplateRejected, match="not supported"):
            await importer.import_workspace(document, workspace_id="ws")
        assert await templates.list_templates() == [existing]
        assert await layouts.load_layout(scope) == before

    asyncio.run(scenario())


def test_yaml_depth_matches_the_json_container_bound() -> None:
    depth = MAX_DOCUMENT_DEPTH - 3
    nested = "{nested: " + "[" * depth + "0" + "]" * depth + "}"
    assert parse_template_document((_YAML_DOC + f"  seed_data: {nested}\n").encode()).seed_data
    deeper = "{nested: " + "[" * (depth + 1) + "0" + "]" * (depth + 1) + "}"
    with pytest.raises(TemplateRejected, match="too deep"):
        parse_template_document((_YAML_DOC + f"  seed_data: {deeper}\n").encode())


def test_yaml_block_depth_is_bounded_without_flow_brackets() -> None:
    def nested_mapping(levels: int) -> bytes:
        lines = [_YAML_DOC + "  seed_data:\n"]
        for i in range(levels):
            lines.append(" " * (4 + 2 * i) + f"k{i}:\n")
        lines.append(" " * (4 + 2 * levels) + "leaf: 1\n")
        return "".join(lines).encode()

    assert parse_template_document(nested_mapping(MAX_DOCUMENT_DEPTH - 3)).seed_data
    with pytest.raises(TemplateRejected, match="too deep"):
        parse_template_document(nested_mapping(MAX_DOCUMENT_DEPTH - 2))


def test_yaml_size_bound() -> None:
    document = _YAML_DOC.encode()
    boundary = document + b" " * (MAX_DOCUMENT_BYTES - len(document))
    assert parse_template_document(boundary).template_id == "portable"
    with pytest.raises(TemplateRejected, match="too large"):
        parse_template_document(boundary + b" ")


# ---------------------------------------------------------------------------
# run_graph_document is validated by the canonical graph layer before writes
# ---------------------------------------------------------------------------


def _graph_document() -> dict[str, Any]:
    return {
        "template_id": "pattern-graph",
        "workspace_id": "source-ws",
        "version": 1,
        "name": "Pattern graph",
        "nodes": [
            {"node_id": "n1", "node_type": "tool", "name": "first"},
            {"node_id": "n2", "node_type": "tool", "name": "second"},
        ],
        "edges": [{"from_node": "n1", "to_node": "n2"}],
    }


def _document_with_graph(graph: dict[str, Any], fmt: str) -> bytes:
    template: dict[str, Any] = {
        "template_id": "portable",
        "name": "Portable",
        "version": "1.2.3",
        "run_graph_document": graph,
    }
    if fmt == "json":
        return json.dumps({"schema_version": 1, "template": template}).encode()
    body = yaml.safe_dump(graph, sort_keys=True)
    return (_YAML_DOC + "  run_graph_document:\n" + textwrap.indent(body, "    ")).encode()


def test_run_graph_document_validates_through_the_canonical_graph_layer() -> None:
    async def scenario() -> None:
        document = _document_with_graph(_graph_document(), "json")
        template = parse_template_document(document)
        assert template.run_graph_document is not None
        GraphTemplate.model_validate(template.run_graph_document)
        importer, templates, _layouts = _consumer()
        await importer.import_workspace(document, workspace_id="ws")
        stored = await templates.get_template("portable")
        assert stored is not None and stored.run_graph_document == template.run_graph_document

    asyncio.run(scenario())


@pytest.mark.parametrize("fmt", ["json", "yaml"])
def test_malformed_graph_document_refused_before_any_write(fmt: str) -> None:
    async def scenario() -> None:
        graph = _graph_document()
        graph["edges"] = [{"from_node": "n1", "to_node": "ghost"}]
        document = _document_with_graph(graph, fmt)
        importer, templates, layouts = _consumer()
        existing = WorkspaceTemplate(template_id="portable", name="Existing", version="1.2.3")
        await templates.save_template(existing)
        scope = CompositionScope(host="home", workspace_id="ws")
        before = await layouts.save_layout(scope, CompositionLayout())
        with pytest.raises(TemplateRejected, match="references a node outside graph template"):
            await importer.import_workspace(document, workspace_id="ws")
        assert await templates.list_templates() == [existing]
        assert await layouts.load_layout(scope) == before

    asyncio.run(scenario())


def test_graph_document_runtime_state_refused() -> None:
    graph = _graph_document()
    graph["metadata"] = {"run_id": "r-1"}
    with pytest.raises(TemplateRejected, match="run_graph_document"):
        parse_template_document(_document_with_graph(graph, "json"))
