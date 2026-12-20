"""Strict interchange regressions through the existing Workshop consumer (#3151)."""

from __future__ import annotations

import asyncio
import json

import pytest

from maistro.workshop.importer import (
    WorkspaceTemplateImporter,
    canonical_document_bytes,
    parse_template_document,
)
from maistro.workshop.model import (
    CompositionLayout,
    CompositionScope,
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
